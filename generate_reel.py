import argparse
import hashlib
import html
import json
import os
import re
import subprocess
import tempfile
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo
from playwright.sync_api import sync_playwright

PT_TZ = ZoneInfo("America/Los_Angeles")
HISTORY_FILE = "reel_history.json"
COVER_SECONDS = 2.6
DOG_SECONDS = 3.2
CTA_SECONDS = 4.0

PLACEHOLDER_NAMES = {
    "laas", "unknown", "unnamed", "no name", "n/a", "na", "none",
    "dog", "urgent dog", "shelter dog", "available", "stray",
}

EXPIRED_STATUS_KEYWORDS = (
    "EXPIRED",
    "DEADLINE PASSED",
    "PAST DEADLINE",
    "EUTHANIZED",
    "ADOPTED",
    "RESCUED",
    "RECLAIMED",
    "PULLED",
    "SAFE",
    "NO LONGER AVAILABLE",
)

DEADLINE_KEYWORDS = (
    "DEADLINE",
    "FINAL CALL",
    "EUTHANASIA",
    "OUT OF TIME",
    "RED LIST",
    "LAST CALL",
)

PLACEHOLDER_URL_KEYWORDS = (
    "no_image",
    "no-image",
    "noimage",
    "placeholder",
    "default_dog",
    "default-pet",
    "not_available",
    "coming_soon",
)

# Add MD5 hashes of any shelter "No Image Available" graphics if encountered
KNOWN_PLACEHOLDER_HASHES: set[str] = set()
_VALID_PHOTO_CACHE: dict[str, bool] = {}


def load_shelters_lookup() -> dict[str, dict]:
    """Loads shelters.json if present, keyed by lowercase slug and name."""
    if not os.path.exists("shelters.json"):
        return {}
    try:
        with open("shelters.json", "r", encoding="utf-8") as f:
            shelters = json.load(f)
        lookup: dict[str, dict] = {}
        for s in shelters:
            slug = (s.get("slug") or "").strip().lower()
            name = (s.get("name") or "").strip().lower()
            if slug:
                lookup[slug] = s
            if name:
                lookup[name] = s
        return lookup
    except Exception:
        return {}


def matches_shelter(dog: dict, shelter_query: str) -> bool:
    """Matches a dog against a shelter name, slug, or city query."""
    q = re.sub(r"[^a-z0-9]+", " ", shelter_query.lower()).strip()
    if not q:
        return True
    haystack = " ".join(
        str(dog.get(k) or "")
        for k in ("shelter_slug", "shelter", "city")
    ).lower()
    norm_hay = re.sub(r"[^a-z0-9]+", " ", haystack).strip()
    return q in norm_hay


def has_real_photo(dog: dict) -> bool:
    """Verifies photo_url exists, loads cleanly, and isn't a tiny/gray shelter placeholder graphic."""
    photo_url = (dog.get("photo_url") or "").strip()
    if not photo_url.startswith("http"):
        return False

    lower_url = photo_url.lower()
    if any(kw in lower_url for kw in PLACEHOLDER_URL_KEYWORDS):
        return False

    if photo_url in _VALID_PHOTO_CACHE:
        return _VALID_PHOTO_CACHE[photo_url]

    try:
        req = urllib.request.Request(
            photo_url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; UrgentPawsBot/1.0)"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            if resp.status != 200:
                _VALID_PHOTO_CACHE[photo_url] = False
                return False
            data = resp.read()

        if len(data) < 4500:
            _VALID_PHOTO_CACHE[photo_url] = False
            return False

        img_hash = hashlib.md5(data).hexdigest()
        if img_hash in KNOWN_PLACEHOLDER_HASHES:
            _VALID_PHOTO_CACHE[photo_url] = False
            return False

        _VALID_PHOTO_CACHE[photo_url] = True
        return True
    except Exception:
        _VALID_PHOTO_CACHE[photo_url] = False
        return False


def is_listing_still_active(dog: dict) -> bool:
    """Checks shelter_url (when present) to ensure the dog wasn't pulled/adopted since last scrape."""
    shelter_url = (dog.get("shelter_url") or dog.get("url") or "").strip()
    if not shelter_url.startswith("http"):
        return True

    try:
        req = urllib.request.Request(
            shelter_url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; UrgentPawsBot/1.0)"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            if resp.status != 200:
                return False
            body = resp.read(65536).decode("utf-8", errors="ignore").lower()
            if any(phrase in body for phrase in ("no longer available", "animal not found", "pet not found")):
                return False
        return True
    except Exception:
        return True


def extract_display_name(dog: dict) -> tuple[str, bool]:
    """Returns (clean_display_name, is_fallback_name), ignoring IDs and shelter acronyms."""
    aid = (dog.get("animal_id") or "").strip()
    raw_name = (dog.get("name") or "").strip()
    clean_name = (
        re.sub(rf"#?\s*{re.escape(aid)}\b", "", raw_name, flags=re.IGNORECASE).strip(" -–|:")
        if aid
        else raw_name
    )
    if clean_name and clean_name.lower() not in PLACEHOLDER_NAMES and not clean_name.isdigit():
        return clean_name, False
    return (f"Urgent Dog #{aid}" if aid else "Urgent Shelter Dog"), True


def parse_deadline_days_away(dog: dict) -> int | None:
    """Returns days from today (PT) until an explicit calendar deadline."""
    text = " ".join(
        str(dog.get(k) or "")
        for k in ("deadline_or_urgency", "deadline", "exit_date", "euthanasia_date", "transport_note")
    ).strip()
    if not text:
        return None

    today_pt = datetime.now(PT_TZ).date()
    upper = text.upper()

    if re.search(r"\b(?:DEADLINE|DUE|EXIT|EUTHANASIA)\b.*\bTODAY\b", upper):
        return 0
    if re.search(r"\b(?:DEADLINE|DUE|EXIT|EUTHANASIA)\b.*\bTOMORROW\b", upper):
        return 1

    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b", text)
    if m:
        month, day, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if year < 100:
            year += 2000
        try:
            return (datetime(year, month, day, tzinfo=PT_TZ).date() - today_pt).days
        except ValueError:
            pass

    m_iso = re.search(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", text)
    if m_iso:
        try:
            d_iso = datetime(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)), tzinfo=PT_TZ).date()
            return (d_iso - today_pt).days
        except ValueError:
            pass

    m_short = re.search(
        r"\b(?:DEADLINE|DUE|EXIT|BY|BEFORE)(?:\s+[A-Z]{3,9})?\s+(\d{1,2})/(\d{1,2})\b",
        upper,
    )
    if m_short:
        month, day = int(m_short.group(1)), int(m_short.group(2))
        try:
            candidate = datetime(today_pt.year, month, day, tzinfo=PT_TZ).date()
            if (candidate - today_pt).days < -180:
                candidate = datetime(today_pt.year + 1, month, day, tzinfo=PT_TZ).date()
            return (candidate - today_pt).days
        except ValueError:
            pass

    return None


def is_deadline_expired(dog: dict, days_away: int | None) -> bool:
    """Strictly filters out any dog whose deadline has passed or whose status is closed."""
    if days_away is not None and days_away < 0:
        return True

    combined = " ".join(
        str(dog.get(k) or "")
        for k in ("deadline_or_urgency", "deadline", "status", "needs_type", "transport_note")
    ).upper()

    return any(kw in combined for kw in EXPIRED_STATUS_KEYWORDS)


def has_active_deadline(dog: dict, days_away: int | None) -> bool:
    """Returns True if the dog has a parsed deadline date or explicit deadline/red-list urgency text."""
    if days_away is not None:
        return True
    urgency_text = " ".join(
        str(dog.get(k) or "") for k in ("deadline_or_urgency", "deadline", "exit_date", "euthanasia_date")
    ).upper()
    return any(k in urgency_text for k in DEADLINE_KEYWORDS)


def load_history() -> dict:
    if not os.path.exists(HISTORY_FILE):
        return {"dog_ids": [], "shelters": []}
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                return {"dog_ids": data, "shelters": []}
            if isinstance(data, dict):
                return {
                    "dog_ids": data.get("dog_ids", []),
                    "shelters": data.get("shelters", []),
                }
    except Exception:
        pass
    return {"dog_ids": [], "shelters": []}


def save_history_batch(dogs: list[dict], record_shelters: bool = True) -> None:
    hist = load_history()
    ids = list(hist["dog_ids"])
    shelters = list(hist["shelters"])

    for d in dogs:
        dog_id = d.get("id") or d.get("animal_id") or ""
        shelter = (d.get("shelter") or "").strip().lower()
        if dog_id:
            ids = [x for x in ids if x != dog_id]
            ids.append(dog_id)
        if record_shelters and shelter:
            shelters.append(shelter)

    hist["dog_ids"] = ids[-60:]
    hist["shelters"] = shelters[-20:]
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(hist, f, indent=2)
        f.write("\n")


def clean_shelter_label(shelter: str, city: str, aid: str = "") -> str:
    s = re.sub(r"\s+", " ", (shelter or "California Municipal Shelter")).strip()
    s = re.sub(r"\(?\s*Success Story.*$", "", s, flags=re.IGNORECASE).strip()
    if aid:
        s = re.sub(rf"\s*#?\s*{re.escape(aid)}\b", "", s, flags=re.IGNORECASE).strip()
    s = re.sub(r"\(\s*\)", "", s).strip()
    if city and city.lower() not in s.lower() and "(" not in s:
        s = f"{s} ({city}, CA)"
    return s


def load_dogs_by_ids(target_ids: list[str]) -> list[dict]:
    if not os.path.exists("dogs.json"):
        raise FileNotFoundError("dogs.json not found. Run fetch_dogs.py first.")
    with open("dogs.json", "r", encoding="utf-8") as f:
        all_dogs = json.load(f)

    by_id = {(d.get("id") or "").lower().strip(): d for d in all_dogs}
    by_aid = {(d.get("animal_id") or "").lower().strip(): d for d in all_dogs}

    matched: list[dict] = []
    for tid in target_ids:
        key = tid.lower().strip().lstrip("#")
        dog = by_id.get(key) or by_aid.get(key) or by_aid.get(key.split("-")[-1])
        if dog:
            matched.append(dog)
    return matched


def select_reel_dogs(
    count: int = 5,
    exclude_ids: set[str] | None = None,
    shelter_filter: str = "",
    deadlines_only: bool = False,
    save_history: bool = True,
) -> list[dict]:
    if not os.path.exists("dogs.json"):
        raise FileNotFoundError("dogs.json not found. Run fetch_dogs.py first.")

    with open("dogs.json", "r", encoding="utf-8") as f:
        dogs = json.load(f)

    if not isinstance(dogs, list) or not dogs:
        raise ValueError("dogs.json is empty.")

    hist = load_history()
    recently_featured = set(hist["dog_ids"])
    recent_shelters = set(hist["shelters"][-5:])
    excluded = {x.lower().strip() for x in (exclude_ids or set())}

    pool: list[tuple[dict, int | None]] = []
    for d in dogs:
        if shelter_filter and not matches_shelter(d, shelter_filter):
            continue

        uid = (d.get("id") or "").lower().strip()
        aid = (d.get("animal_id") or "").lower().strip()
        if uid in excluded or aid in excluded:
            continue

        days_away = parse_deadline_days_away(d)
        if is_deadline_expired(d, days_away):
            continue
        if deadlines_only and not has_active_deadline(d, days_away):
            continue
        pool.append((d, days_away))

    if not pool:
        scope = f" for shelter '{shelter_filter}'" if shelter_filter else ""
        mode = " with deadlines" if deadlines_only else ""
        raise ValueError(f"No active non-expired dogs{mode} found in dogs.json{scope}.")

    def rank_key(item: tuple[dict, int | None]) -> tuple:
        d, days_away = item
        dog_uid = d.get("id") or d.get("animal_id") or ""
        already_used = 1 if dog_uid in recently_featured else 0
        has_url = 0 if (d.get("photo_url") or "").startswith("http") else 1
        shelter_key = (d.get("shelter") or "").strip().lower()
        recent_shelter_penalty = 0 if shelter_filter else (1 if shelter_key in recent_shelters else 0)
        _, is_fallback_name = extract_display_name(d)
        has_real_name = 1 if is_fallback_name else 0

        urgency_text = " ".join(
            str(d.get(k) or "") for k in ("deadline_or_urgency", "deadline", "exit_date", "euthanasia_date")
        ).upper()

        if days_away is not None:
            deadline_tier = 0
            day_tiebreak = days_away
        elif any(k in urgency_text for k in DEADLINE_KEYWORDS):
            deadline_tier = 1
            day_tiebreak = 999
        else:
            deadline_tier = 2
            day_tiebreak = 999

        return (
            has_url,
            deadline_tier,
            day_tiebreak,
            already_used,
            recent_shelter_penalty,
            has_real_name,
        )

    pool.sort(key=rank_key)

    verified_pool: list[dict] = []
    for d, _ in pool:
        if len(verified_pool) >= count * 3:
            break
        if not has_real_photo(d):
            continue
        if not is_listing_still_active(d):
            continue
        verified_pool.append(d)

    if len(verified_pool) < count:
        seen = {id(x) for x in verified_pool}
        for d, _ in pool:
            if id(d) not in seen and (d.get("photo_url") or "").startswith("http"):
                verified_pool.append(d)
            if len(verified_pool) >= count:
                break

    if shelter_filter:
        chosen = verified_pool[:count]
    else:
        chosen = []
        used_shelters_in_batch: set[str] = set()
        remainder: list[dict] = []

        for d in verified_pool:
            if len(chosen) >= count:
                break
            s_key = (d.get("shelter") or "").strip().lower()
            if s_key and s_key not in used_shelters_in_batch:
                chosen.append(d)
                used_shelters_in_batch.add(s_key)
            else:
                remainder.append(d)

        for d in remainder:
            if len(chosen) >= count:
                break
            chosen.append(d)

    if save_history:
        save_history_batch(chosen, record_shelters=not bool(shelter_filter))
    return chosen


def resolve_shelter_context(dogs: list[dict], shelter_filter: str = "") -> dict | None:
    """Returns shelter metadata if all dogs belong to one shelter or --shelter was specified."""
    if not dogs:
        return None
    slugs = {(d.get("shelter_slug") or "").strip().lower() for d in dogs if d.get("shelter_slug")}
    names = {(d.get("shelter") or "").strip() for d in dogs if d.get("shelter")}
    if not shelter_filter and len(slugs) > 1 and len(names) > 1:
        return None

    lookup = load_shelters_lookup()
    first = dogs[0]
    slug_key = (first.get("shelter_slug") or "").strip().lower()
    name_key = (first.get("shelter") or "").strip().lower()
    cfg = lookup.get(slug_key) or lookup.get(name_key) or {}

    shelter_name = cfg.get("name") or first.get("shelter") or shelter_filter
    city = first.get("city") or ""
    county = first.get("county") or ""
    address = cfg.get("address") or ", ".join(x for x in [city, f"{county} County" if county else "", "CA"] if x)
    return {
        "name": shelter_name,
        "city": city,
        "county": county,
        "address": address,
        "rescue_email": cfg.get("rescue_email") or first.get("rescue_email") or "",
    }


def base_vertical_shell(body_html: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=1080, initial-scale=1" />
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{
      width: 1080px;
      height: 1920px;
      overflow: hidden;
      background: #0f172a;
      color: #ffffff;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }}
  </style>
</head>
<body>
{body_html}
</body>
</html>
"""


def build_cover_slide_html(dogs: list[dict], shelter_ctx: dict | None = None) -> str:
    today_label = datetime.now(PT_TZ).strftime("%b %d, %Y")
    all_with_photos = [d for d in dogs if (d.get("photo_url") or "").startswith("http")]
    featured = all_with_photos[:4]
    extra_count = max(0, len(dogs) - len(featured))

    if shelter_ctx:
        pill_label = f"🚨 {shelter_ctx['name']}"
        headline = f"{len(dogs)} Urgent Dog{'s' if len(dogs) != 1 else ''} at {shelter_ctx['name']}"
        sub_line = shelter_ctx["address"]
    else:
        pill_label = "🚨 California Red List"
        headline = f"{len(dogs)} Urgent Shelter Dog{'s' if len(dogs) != 1 else ''} Out of Time"
        regions = []
        for d in dogs:
            loc = (d.get("county") or d.get("city") or "").strip()
            if loc and loc not in regions:
                regions.append(loc)
        sub_line = " • ".join(regions[:4]) if regions else "California Municipal Shelters"

    count = len(featured)
    if count <= 1:
        grid_css = "grid-template-columns: 1fr; grid-template-rows: 1fr;"
    elif count == 2:
        grid_css = "grid-template-columns: 1fr; grid-template-rows: 1fr 1fr;"
    elif count == 3:
        grid_css = "grid-template-columns: 1fr 1fr; grid-template-rows: 1.15fr 0.85fr;"
    else:
        grid_css = "grid-template-columns: 1fr 1fr; grid-template-rows: 1fr 1fr;"

    cells_html = []
    for idx, d in enumerate(featured):
        p = html.escape((d.get("photo_url") or "").strip())
        d_name, _ = extract_display_name(d)
        span_style = ' style="grid-column: span 2;"' if (count == 3 and idx == 0) else ""
        more_pill = (
            f'<span class="more-pill">+{extra_count} more inside</span>'
            if (idx == len(featured) - 1 and extra_count > 0)
            else ""
        )
        cells_html.append(
            f'<div class="cell"{span_style}>'
            f'<img src="{p}" alt="{html.escape(d_name)}" />'
            f'{more_pill}'
            f'<div class="cell-fade"></div>'
            f'<div class="cell-tag"><strong>{html.escape(d_name)}</strong></div>'
            f'</div>'
        )
    grid_cells = "".join(cells_html)

    return base_vertical_shell(f"""
  <style>
    .cover {{
      position: relative;
      width: 1080px;
      height: 1920px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      padding: 115px 48px 155px;
      background: #0f172a;
    }}
    .top-bar {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 14px;
    }}
    .pill-red {{
      background: #dc2626;
      color: #fff;
      font-size: 25px;
      font-weight: 900;
      padding: 12px 22px;
      border-radius: 999px;
      letter-spacing: 0.03em;
      text-transform: uppercase;
    }}
    .pill-date {{
      background: #1e293b;
      border: 2px solid rgba(255,255,255,0.22);
      color: #f8fafc;
      font-size: 25px;
      font-weight: 700;
      padding: 10px 20px;
      border-radius: 999px;
      flex-shrink: 0;
    }}
    .showcase-grid {{
      margin: 26px 0;
      flex: 1;
      display: grid;
      {grid_css}
      gap: 14px;
      min-height: 0;
    }}
    .cell {{
      position: relative;
      border-radius: 24px;
      overflow: hidden;
      background: #1e293b;
      border: 2px solid rgba(255,255,255,0.14);
      box-shadow: 0 12px 28px rgba(0,0,0,0.45);
    }}
    .cell img {{
      width: 100%;
      height: 100%;
      object-fit: cover;
      object-position: center 20%;
      filter: brightness(1.06) contrast(1.05) saturate(1.08);
    }}
    .more-pill {{
      position: absolute;
      top: 16px;
      right: 16px;
      z-index: 5;
      background: rgba(15, 23, 42, 0.88);
      border: 1.5px solid rgba(255,255,255,0.3);
      color: #ffffff;
      font-size: 21px;
      font-weight: 800;
      padding: 7px 14px;
      border-radius: 999px;
    }}
    .cell-fade {{
      position: absolute;
      inset: 0;
      background: linear-gradient(180deg, rgba(15,23,42,0) 68%, rgba(15,23,42,0.88) 100%);
    }}
    .cell-tag {{
      position: absolute;
      left: 20px;
      right: 20px;
      bottom: 16px;
    }}
    .cell-tag strong {{
      font-size: 32px;
      font-weight: 900;
      color: #ffffff;
      text-shadow: 0 2px 8px rgba(0,0,0,0.75);
    }}
    .hero-copy {{
      padding-top: 4px;
    }}
    .kicker {{
      font-size: 26px;
      font-weight: 800;
      color: #fca5a5;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      margin-bottom: 10px;
    }}
    h1 {{
      font-size: 62px;
      font-weight: 900;
      line-height: 1.06;
      letter-spacing: -0.02em;
      color: #ffffff;
    }}
    .sub {{
      margin-top: 12px;
      font-size: 29px;
      line-height: 1.3;
      color: #cbd5e1;
      font-weight: 600;
    }}
    .cta-bar {{
      margin-top: 24px;
      background: #dc2626;
      border-radius: 20px;
      padding: 20px 28px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 28px;
      font-weight: 900;
      box-shadow: 0 12px 30px rgba(220, 38, 38, 0.35);
    }}
  </style>
  <div class="cover">
    <div class="top-bar">
      <span class="pill-red">{html.escape(pill_label)}</span>
      <span class="pill-date">{html.escape(today_label)}</span>
    </div>
    <div class="showcase-grid">{grid_cells}</div>
    <div class="hero-copy">
      <div class="kicker">2–4 Week Fosters &amp; Rescues Needed</div>
      <h1>{html.escape(headline)}</h1>
      <p class="sub">{html.escape(sub_line)}</p>
      <div class="cta-bar">
        <span>How to foster or pull before deadline</span>
        <span>urgentpaws.org</span>
      </div>
    </div>
  </div>
""")


def build_dog_slide_html(dog: dict, index: int, total: int) -> str:
    aid = (dog.get("animal_id") or "").strip()
    display_name, is_fallback_name = extract_display_name(dog)

    shelter = clean_shelter_label(dog.get("shelter") or "", dog.get("city") or "", aid)
    badge = dog.get("deadline_or_urgency") or "URGENT DEADLINE"
    needs = dog.get("needs_type") or "Needs Immediate Rescue, Foster, or Adopter"
    reason_tag = (dog.get("reason_tag") or "").strip()

    raw_note = (dog.get("transport_note") or "").strip()
    if re.match(r"^active on laas", raw_note, re.IGNORECASE):
        raw_note = ""
    if not raw_note and reason_tag and reason_tag.lower() != "urgent deadline":
        raw_note = f"Flagged: {reason_tag}"

    photo = (dog.get("photo_url") or "").strip()
    meta = " • ".join(
        html.escape(x)
        for x in [dog.get("breed", ""), dog.get("age", ""), dog.get("size", "")]
        if x
    )

    if photo:
        escaped_photo = html.escape(photo)
        escaped_name = html.escape(display_name)
        img_html = (
            f'<img class="bg-blur" src="{escaped_photo}" alt="" />'
            f'<div class="fg-frame"><img class="fg-dog" src="{escaped_photo}" alt="{escaped_name}" /></div>'
        )
    else:
        img_html = '<div class="placeholder">Photo on Official Shelter Listing</div>'

    return base_vertical_shell(f"""
  <style>
    .stage {{
      position: relative;
      width: 1080px;
      height: 1920px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
    }}
    .photo-box {{
      position: absolute;
      top: 0;
      left: 0;
      width: 1080px;
      height: 1380px;
      overflow: hidden;
      background: #0f172a;
    }}
    .photo-box img.bg-blur {{
      position: absolute;
      inset: -40px;
      width: calc(100% + 80px);
      height: calc(100% + 80px);
      object-fit: cover;
      filter: blur(28px) brightness(0.45) saturate(0.9);
      transform: scale(1.1);
    }}
    .fg-frame {{
      position: absolute;
      top: 190px;
      left: 0;
      width: 1080px;
      height: 1060px;
      overflow: hidden;
      display: flex;
      align-items: center;
      justify-content: center;
    }}
    .photo-box img.fg-dog {{
      width: 100%;
      height: 100%;
      object-fit: contain;
      object-position: center center;
      filter: brightness(1.07) contrast(1.06) saturate(1.08) drop-shadow(0 16px 36px rgba(0,0,0,0.65));
    }}
    .placeholder {{
      width: 100%;
      height: 100%;
      display: flex;
      align-items: center;
      justify-content: center;
      color: #cbd5e1;
      font-size: 34px;
      font-weight: 600;
    }}
    .top-gradient {{
      position: relative;
      z-index: 10;
      background: linear-gradient(180deg, rgba(15,23,42,0.88) 0%, rgba(15,23,42,0.35) 75%, rgba(15,23,42,0) 100%);
      padding: 120px 48px 40px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
    }}
    .urgent-pill {{
      background: #dc2626;
      color: #ffffff;
      font-size: 28px;
      font-weight: 900;
      letter-spacing: 0.04em;
      text-transform: uppercase;
      padding: 13px 26px;
      border-radius: 999px;
      box-shadow: 0 8px 24px rgba(0,0,0,0.45);
    }}
    .counter-pill {{
      background: rgba(15, 23, 42, 0.82);
      border: 2px solid rgba(255,255,255,0.28);
      color: #f8fafc;
      font-size: 27px;
      font-weight: 800;
      padding: 11px 22px;
      border-radius: 999px;
      flex-shrink: 0;
    }}
    .bottom-card {{
      position: relative;
      z-index: 10;
      margin-top: auto;
      background: linear-gradient(180deg, rgba(15,23,42,0) 0%, rgba(15,23,42,0.94) 11%, #0f172a 18%, #0f172a 100%);
      padding: 58px 52px 155px;
    }}
    .name-row {{
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: 20px;
    }}
    .name-row h1 {{
      font-size: 64px;
      font-weight: 900;
      line-height: 1.06;
      letter-spacing: -0.02em;
      color: #ffffff;
    }}
    .aid {{
      font-size: 36px;
      font-weight: 800;
      color: #93c5fd;
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      flex-shrink: 0;
    }}
    .shelter {{
      margin-top: 10px;
      font-size: 34px;
      font-weight: 700;
      color: #f8fafc;
    }}
    .meta {{
      margin-top: 8px;
      font-size: 30px;
      color: #cbd5e1;
      font-weight: 500;
    }}
    .needs-box {{
      margin-top: 18px;
      display: inline-block;
      background: rgba(220, 38, 38, 0.22);
      border: 2px solid #ef4444;
      color: #fecaca;
      font-size: 28px;
      font-weight: 800;
      padding: 10px 22px;
      border-radius: 14px;
    }}
    .note {{
      margin-top: 14px;
      font-size: 27px;
      color: #e2e8f0;
      line-height: 1.35;
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
      overflow: hidden;
    }}
    .cta-bar {{
      margin-top: 24px;
      background: #dc2626;
      color: #ffffff;
      border-radius: 20px;
      padding: 20px 30px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      box-shadow: 0 12px 30px rgba(220, 38, 38, 0.35);
    }}
    .cta-bar span {{
      font-size: 28px;
      font-weight: 700;
    }}
    .cta-bar strong {{
      font-size: 34px;
      font-weight: 900;
    }}
  </style>
  <div class="stage">
    <div class="photo-box">
      {img_html}
    </div>
    <header class="top-gradient">
      <span class="urgent-pill">🚨 {html.escape(badge)}</span>
      <span class="counter-pill">{index} of {total}</span>
    </header>
    <section class="bottom-card">
      <div class="name-row">
        <h1>{html.escape(display_name)}</h1>
        {f'<span class="aid">#{html.escape(aid)}</span>' if (aid and not is_fallback_name) else ''}
      </div>
      <p class="shelter">{html.escape(shelter)}</p>
      {f'<p class="meta">{meta}</p>' if meta else ''}
      <div class="needs-box">{html.escape(needs)}</div>
      {f'<p class="note">{html.escape(raw_note)}</p>' if raw_note else ''}
      <div class="cta-bar">
        <span>Foster steps &amp; rescue contacts:</span>
        <strong>urgentpaws.org</strong>
      </div>
    </section>
  </div>
""")


def build_cta_slide_html(shelter_ctx: dict | None = None) -> str:
    local_label = f"{shelter_ctx['city']} / local" if (shelter_ctx and shelter_ctx.get("city")) else "California"
    return base_vertical_shell(f"""
  <style>
    .cta-slide {{
      width: 1080px;
      height: 1920px;
      padding: 150px 64px 185px;
      background: #0f172a;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
    }}
    .badge {{
      align-self: flex-start;
      background: rgba(220, 38, 38, 0.22);
      border: 2px solid #ef4444;
      color: #fecaca;
      font-size: 28px;
      font-weight: 800;
      padding: 12px 26px;
      border-radius: 999px;
      text-transform: uppercase;
    }}
    h2 {{
      font-size: 78px;
      font-weight: 900;
      line-height: 1.06;
      letter-spacing: -0.02em;
      margin-top: 32px;
    }}
    .steps {{
      margin-top: 48px;
      display: flex;
      flex-direction: column;
      gap: 28px;
    }}
    .step {{
      background: #1e293b;
      border: 1px solid rgba(255,255,255,0.14);
      border-radius: 24px;
      padding: 32px 36px;
    }}
    .step strong {{
      display: block;
      font-size: 35px;
      font-weight: 800;
      color: #ffffff;
      margin-bottom: 10px;
    }}
    .step span {{
      font-size: 29px;
      color: #cbd5e1;
      line-height: 1.38;
    }}
    .url-box {{
      background: #dc2626;
      border-radius: 26px;
      padding: 36px 40px;
      text-align: center;
      box-shadow: 0 14px 34px rgba(220, 38, 38, 0.35);
    }}
    .url-box small {{
      display: block;
      font-size: 28px;
      font-weight: 700;
      color: #fee2e2;
      margin-bottom: 10px;
    }}
    .url-box strong {{
      font-size: 52px;
      font-weight: 900;
      letter-spacing: -0.01em;
    }}
  </style>
  <div class="cta-slide">
    <div>
      <span class="badge">Live Feed • Updated Every 3 Hours</span>
      <h2>How to Save One of These Dogs Today</h2>
      <div class="steps">
        <div class="step">
          <strong>1. Offer a 2–4 Week Foster Spot</strong>
          <span>Even "Rescue Only" dogs can be pulled when a foster steps up first—rescues typically cover vet care and supplies.</span>
        </div>
        <div class="step">
          <strong>2. Tap "Foster / Pull Info" on Any Card</strong>
          <span>Get regional rescue contacts, shelter links, and one-tap foster or pull messages at UrgentPaws.</span>
        </div>
        <div class="step">
          <strong>3. Share to Your Story or Tag a Rescue</strong>
          <span>Most dogs get saved because one reshare reached the right {html.escape(local_label)} foster before time ran out.</span>
        </div>
      </div>
    </div>
    <div class="url-box">
      <small>Tap link in bio for live deadlines &amp; foster steps</small>
      <strong>urgentpaws.org</strong>
    </div>
  </div>
""")


def write_caption(dogs: list[dict], shelter_ctx: dict | None = None) -> None:
    today_short = datetime.now(PT_TZ).strftime("%b %d")
    dog_lines = []
    for i, d in enumerate(dogs, start=1):
        aid = (d.get("animal_id") or "").strip()
        display_name, is_fallback = extract_display_name(d)
        label = display_name if is_fallback else (f"{display_name} ({aid})" if aid else display_name)
        shelter = clean_shelter_label(d.get("shelter") or "", d.get("city") or "", aid)
        badge = d.get("deadline_or_urgency") or "Urgent"
        dog_uid = d.get("id") or aid
        link = f"https://www.urgentpaws.org/?dog={dog_uid}" if dog_uid else "https://www.urgentpaws.org"
        dog_lines.append(f"{i}. {label} - {shelter} [{badge}]\n   {link}")

    if shelter_ctx:
        header_line = f"🚨 {shelter_ctx['name'].upper()} URGENT LIST ({today_short}) - Can you offer a 2 to 4 week foster spot?"
        shelter_tag = "#" + re.sub(r"[^a-zA-Z0-9]", "", shelter_ctx["name"])
        city_tag = f"#{re.sub(r'[^a-zA-Z0-9]', '', shelter_ctx['city'])}Dogs" if shelter_ctx.get("city") else "#CaliforniaDogs"
        hashtags = f"{shelter_tag} {city_tag} #FosterSavesLives #CaliforniaShelterDogs #AdoptDontShop"
    else:
        header_line = f"🚨 CALIFORNIA URGENT SHELTER LIST ({today_short}) - Can you offer a 2 to 4 week foster spot?"
        hashtags = "#FosterSavesLives #CaliforniaShelterDogs #UrgentDogs #AdoptDontShop #ShelterDogsOfInstagram"

    lines = [
        header_line,
        "",
        "Even 'Rescue Only' dogs can be pulled when a temporary foster steps up first (partner rescues typically cover vet care and supplies).",
        "",
        *dog_lines,
        "",
        "Tap the link in bio (urgentpaws.org) and hit 'Foster / Pull Info' on any dog for exact steps, regional rescue contacts, or direct shelter links - or share this Reel to your Story.",
        "",
        hashtags,
    ]

    caption_text = "\n".join(lines) + "\n"
    with open("reel_caption.txt", "w", encoding="utf-8") as f:
        f.write(caption_text)


def generate_slideshow_video(
    dogs: list[dict],
    out_mp4: str = "latest_reel.mp4",
    shelter_ctx: dict | None = None,
) -> None:
    slides: list[tuple[str, str, float]] = [
        ("slide_01_cover.png", build_cover_slide_html(dogs, shelter_ctx), COVER_SECONDS),
    ]
    for idx, dog in enumerate(dogs, start=1):
        slides.append((f"slide_{idx + 1:02d}_dog.png", build_dog_slide_html(dog, idx, len(dogs)), DOG_SECONDS))
    slides.append((f"slide_{len(dogs) + 2:02d}_cta.png", build_cta_slide_html(shelter_ctx), CTA_SECONDS))

    total_seconds = round(sum(dur for _, _, dur in slides), 2)

    with tempfile.TemporaryDirectory() as tmpdir:
        png_entries: list[tuple[str, float]] = []

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                viewport={"width": 1080, "height": 1920},
                device_scale_factor=1,
            )
            page = context.new_page()

            for filename, slide_html, dur in slides:
                html_path = os.path.join(tmpdir, filename.replace(".png", ".html"))
                with open(html_path, "w", encoding="utf-8") as f:
                    f.write(slide_html)

                page.goto(f"file://{html_path}", wait_until="networkidle", timeout=30000)
                png_path = os.path.join(tmpdir, filename)
                page.screenshot(path=png_path, type="png")
                png_entries.append((png_path, dur))

            context.close()
            browser.close()

        concat_path = os.path.join(tmpdir, "slides.txt")
        with open(concat_path, "w", encoding="utf-8") as f:
            for p_path, dur in png_entries:
                f.write(f"file '{p_path}'\n")
                f.write(f"duration {dur}\n")
            f.write(f"file '{png_entries[-1][0]}'\n")

        vf_filter = (
            "fps=30,"
            "scale=1080:1920:flags=lanczos,"
            "unsharp=5:5:0.75:5:5:0.0"
        )

        audio_args = (
            ["-stream_loop", "-1", "-i", "audio.mp3"]
            if os.path.exists("audio.mp3")
            else ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
        )

        cmd = [
            "ffmpeg", "-y",
            "-f", "concat", "-safe", "0", "-i", concat_path,
            *audio_args,
            "-vf", vf_filter,
            "-t", f"{total_seconds:.2f}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30",
            "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart",
            out_mp4,
        ]

        subprocess.run(cmd, check=True)
        print(
            f"Generated {out_mp4} ({os.path.getsize(out_mp4)} bytes, "
            f"{len(png_entries)} slides = {total_seconds}s)"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate 9:16 UrgentPaws Reel MP4 and caption")
    parser.add_argument(
        "--ids",
        default="",
        help="Optional comma-separated dog IDs (e.g. stanislaus-a615933,sj-acs-a1417398)",
    )
    parser.add_argument(
        "--shelter",
        default="",
        help="Optional shelter name, slug, or city (e.g. 'Oakland Animal Services' or 'oakland')",
    )
    parser.add_argument(
        "--count",
        type=int,
        default=5,
        help="Max number of dogs to feature (1-8, default: 5)",
    )
    parser.add_argument(
        "--deadlines-only",
        action="store_true",
        help="Only include dogs that have an active deadline or explicit final-call urgency",
    )
    args = parser.parse_args()

    shelter_query = args.shelter.strip()
    target_count = max(1, min(args.count, 8))

    if args.ids.strip():
        requested = [x.strip() for x in args.ids.split(",") if x.strip()]
        dogs = load_dogs_by_ids(requested)
        if len(dogs) < target_count:
            existing = {d.get("id") or d.get("animal_id") or "" for d in dogs}
            try:
                dogs.extend(
                    select_reel_dogs(
                        count=target_count - len(dogs),
                        exclude_ids=existing,
                        shelter_filter=shelter_query,
                        deadlines_only=args.deadlines_only,
                        save_history=False,
                    )
                )
            except ValueError:
                pass
        save_history_batch(dogs, record_shelters=not bool(shelter_query))
    else:
        dogs = select_reel_dogs(
            count=target_count,
            shelter_filter=shelter_query,
            deadlines_only=args.deadlines_only,
        )

    shelter_ctx = resolve_shelter_context(dogs, shelter_filter=shelter_query)
    generate_slideshow_video(dogs, out_mp4="latest_reel.mp4", shelter_ctx=shelter_ctx)
    write_caption(dogs, shelter_ctx=shelter_ctx)
    names = [extract_display_name(d)[0] for d in dogs]
    scope_label = shelter_ctx["name"] if shelter_ctx else "Multi-Shelter"
    print(f"Generated {scope_label} Reel featuring: {', '.join(names)}")


if __name__ == "__main__":
    main()
