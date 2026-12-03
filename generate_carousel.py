import argparse
import base64
from datetime import datetime, timedelta
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import html
import json
import os
import threading
from playwright.sync_api import sync_playwright

from generate_reel import (
    HISTORY_FILE,
    PT_TZ,
    clean_shelter_label,
    extract_display_name,
    has_real_photo,
    is_deadline_expired,
    is_listing_still_active,
    load_dogs_by_ids,
    parse_deadline_days_away,
    select_reel_dogs,
)

OUTPUT_DIR = "carousel_slides"
DEFAULT_DOG_COUNT = 10


def load_all_dogs() -> list[dict]:
    if not os.path.exists("dogs.json"):
        return []
    with open("dogs.json", "r", encoding="utf-8") as f:
        data = json.load(f)
        return data if isinstance(data, list) else []


def get_recent_reel_ids(limit: int = 5) -> set[str]:
    if not os.path.exists(HISTORY_FILE):
        return set()
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            hist = json.load(f)
        return {str(x).strip() for x in (hist.get("dog_ids") or [])[-limit:] if x}
    except Exception:
        return set()


def get_effective_days_away(dog: dict, now_pt: datetime) -> int | None:
    """Returns integer days until deadline in PT (0 = today, 1 = tomorrow), preferring deadline_iso."""
    iso = (dog.get("deadline_iso") or "").strip()
    if iso:
        try:
            dl_date = datetime.strptime(iso, "%Y-%m-%d").date()
            return (dl_date - now_pt.date()).days
        except ValueError:
            pass
    return parse_deadline_days_away(dog)


def select_carousel_dogs(
    count: int = DEFAULT_DOG_COUNT,
    exclude_ids: set[str] | None = None,
    include_today: bool = False,
) -> list[dict]:
    """
    Selects up to `count` active dogs with real photos for evening posting:
      Tier 0: Deadline / euth date is TOMORROW (days_away == 1)
      Tier 1: Upcoming explicit deadline in 2+ days (days_away >= 2)
      Tier 2: Other active urgent dogs (and same-day dogs only if include_today=True)
    """
    excluded = {x.lower() for x in (exclude_ids or set())}
    raw_dogs = load_all_dogs()
    now_pt = datetime.now(PT_TZ)
    after_5pm_pt = now_pt.hour >= 17

    valid: list[tuple[int, str, dict]] = []
    seen: set[str] = set()

    for d in raw_dogs:
        uid = (d.get("id") or d.get("animal_id") or "").strip()
        aid = (d.get("animal_id") or "").strip()
        if not uid or uid.lower() in excluded or aid.lower() in excluded or uid.lower() in seen:
            continue

        days_away = get_effective_days_away(d, now_pt)
        if is_deadline_expired(d, days_away):
            continue
        if days_away == 0 and after_5pm_pt and not include_today:
            continue
        if not has_real_photo(d):
            continue
        if not is_listing_still_active(d):
            continue

        seen.add(uid.lower())
        iso = (d.get("deadline_iso") or "").strip()
        badge_up = (d.get("deadline_or_urgency") or "").upper()
        has_deadline_signal = bool(iso) or any(
            k in badge_up for k in ("DEADLINE", "EUTHANASIA", "FINAL CALL", "RED STATUS")
        )

        if days_away == 1:
            tier = 0  # Tomorrow's euthanasia / exit deadline
        elif days_away is not None and days_away >= 2:
            tier = 1  # Upcoming explicit deadline
        elif has_deadline_signal and (days_away is None or days_away > 0):
            tier = 2
        else:
            tier = 3

        sort_iso = iso if iso else "9999-12-31"
        valid.append((tier, sort_iso, d))

    valid.sort(key=lambda t: (t[0], t[1]))
    chosen = [t[2] for t in valid[:count]]

    if len(chosen) < count:
        existing = {d.get("id") or d.get("animal_id") or "" for d in chosen} | (exclude_ids or set())
        chosen.extend(select_reel_dogs(count=count - len(chosen), exclude_ids=existing))

    return chosen[:count]


def resolve_site_base_url(requested_url: str) -> tuple[str, ThreadingHTTPServer | None]:
    """Uses local files via an ephemeral HTTP server if index.html and dogs.json exist locally."""
    if requested_url:
        return requested_url.rstrip("/"), None

    if os.path.exists("index.html") and os.path.exists("dogs.json"):
        handler = partial(SimpleHTTPRequestHandler, directory=os.getcwd())
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return f"http://127.0.0.1:{port}", server

    return "https://www.urgentpaws.org", None


def capture_live_cards_png(browser, dogs: list[dict], base_url: str) -> dict[str, str]:
    """
    Opens each dog's live UrgentPaws card in a 2x Retina mobile viewport,
    hides the card's bottom action buttons, and returns {dog_uid: base64_png}.
    """
    card_context = browser.new_context(
        viewport={"width": 430, "height": 1100},
        device_scale_factor=2,
    )
    page = card_context.new_page()
    captured: dict[str, str] = {}

    for dog in dogs:
        uid = (dog.get("id") or dog.get("animal_id") or "").strip()
        if not uid:
            continue
        target_url = f"{base_url}/?dog={uid}"
        try:
            page.goto(target_url, wait_until="networkidle", timeout=25000)
            page.wait_for_selector("#dogGrid article", timeout=10000)
            page.add_style_tag(
                content="""
                #dogGrid article > div:last-child { display: none !important; }
                #dogGrid article {
                    border-radius: 20px !important;
                    box-shadow: 0 20px 45px rgba(15, 23, 42, 0.14) !important;
                    border: 1px solid #d4d4d4 !important;
                }
                """
            )
            page.wait_for_timeout(350)
            card_loc = page.locator("#dogGrid article").first
            png_bytes = card_loc.screenshot(type="png")
            captured[uid] = base64.b64encode(png_bytes).decode("ascii")
        except Exception as exc:
            print(f"  Warning: Could not capture live card for {uid}: {exc}", flush=True)

    card_context.close()
    return captured


def base_carousel_shell(body_html: str, bg_color: str = "#f5f5f4") -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=1080, initial-scale=1" />
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{
      width: 1080px;
      height: 1350px;
      overflow: hidden;
      background: {bg_color};
      color: #171717;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }}
  </style>
</head>
<body>
{body_html}
</body>
</html>
"""


def build_carousel_cover_html(dogs: list[dict]) -> str:
    now_pt = datetime.now(PT_TZ)
    tomorrow_label = (now_pt + timedelta(days=1)).strftime("%a, %b %d")
    tomorrow_count = sum(1 for d in dogs if get_effective_days_away(d, now_pt) == 1)

    photos = [d.get("photo_url") for d in dogs if (d.get("photo_url") or "").startswith("http")][:4]
    while len(photos) < 4:
        photos.append(photos[0] if photos else "")

    grid_cells = "".join(
        f'<div class="cell"><img src="{html.escape(p)}" alt="" /></div>' if p else '<div class="cell"></div>'
        for p in photos
    )

    regions = []
    for d in dogs:
        loc = (d.get("county") or d.get("city") or "").strip()
        if loc and loc not in regions:
            regions.append(loc)
    region_line = ", ".join(regions[:4]) if regions else "California Municipal Shelters"

    headline = (
        f"{tomorrow_count} Shelter Dogs Facing Tomorrow's Deadline"
        if tomorrow_count >= 3
        else f"{len(dogs)} Urgent Shelter Dogs Need Help Tomorrow"
    )

    return base_carousel_shell(f"""
  <style>
    .cover {{
      position: relative;
      width: 1080px;
      height: 1350px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      padding: 64px 56px 68px;
      background: #0f172a;
      color: #ffffff;
    }}
    .collage {{
      position: absolute;
      inset: 0;
      display: grid;
      grid-template-columns: 1fr 1fr;
      grid-template-rows: 1fr 1fr;
      gap: 6px;
      opacity: 0.48;
    }}
    .cell {{ overflow: hidden; background: #1e293b; }}
    .cell img {{
      width: 100%;
      height: 100%;
      object-fit: cover;
      object-position: center 22%;
      filter: contrast(1.06) saturate(1.08);
    }}
    .vignette {{
      position: absolute;
      inset: 0;
      background: linear-gradient(180deg, rgba(15,23,42,0.88) 0%, rgba(15,23,42,0.40) 42%, rgba(15,23,42,0.97) 100%);
    }}
    .top-bar {{
      position: relative;
      z-index: 10;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }}
    .pill-red {{
      background: #dc2626;
      color: #fff;
      font-size: 26px;
      font-weight: 900;
      padding: 12px 24px;
      border-radius: 999px;
      letter-spacing: 0.04em;
      text-transform: uppercase;
      box-shadow: 0 8px 24px rgba(0,0,0,0.45);
    }}
    .pill-date {{
      background: rgba(15, 23, 42, 0.84);
      border: 2px solid rgba(255,255,255,0.25);
      color: #f8fafc;
      font-size: 25px;
      font-weight: 700;
      padding: 10px 20px;
      border-radius: 999px;
    }}
    .hero-copy {{
      position: relative;
      z-index: 10;
      margin-top: auto;
    }}
    .kicker {{
      font-size: 29px;
      font-weight: 800;
      color: #fca5a5;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      margin-bottom: 14px;
    }}
    h1 {{
      font-size: 74px;
      font-weight: 900;
      line-height: 1.04;
      letter-spacing: -0.025em;
      color: #ffffff;
    }}
    .sub {{
      margin-top: 18px;
      font-size: 32px;
      line-height: 1.32;
      color: #e2e8f0;
      font-weight: 600;
    }}
    .cta-bar {{
      margin-top: 32px;
      background: #dc2626;
      border-radius: 20px;
      padding: 22px 28px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 29px;
      font-weight: 900;
      box-shadow: 0 12px 30px rgba(220, 38, 38, 0.35);
    }}
  </style>
  <div class="cover">
    <div class="collage">{grid_cells}</div>
    <div class="vignette"></div>
    <div class="top-bar">
      <span class="pill-red">TOMORROW'S EUTH LIST</span>
      <span class="pill-date">{html.escape(tomorrow_label)}</span>
    </div>
    <div class="hero-copy">
      <div class="kicker">2-4 Week Fosters &amp; Rescues Needed Tonight</div>
      <h1>{html.escape(headline)}</h1>
      <p class="sub">{html.escape(region_line)}</p>
      <div class="cta-bar">
        <span>Swipe for IDs, deadlines &amp; shelters</span>
        <span>&rarr;</span>
      </div>
    </div>
  </div>
""", bg_color="#0f172a")


def build_live_card_slide_html(card_b64: str, index: int, total: int) -> str:
    """Frames a live UrgentPaws card screenshot onto a clean 1080x1350 4:5 slide."""
    return base_carousel_shell(f"""
  <style>
    .slide {{
      width: 1080px;
      height: 1350px;
      padding: 46px 56px 44px;
      background: #f5f5f4;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
    }}
    .top-bar {{
      display: flex;
      align-items: center;
      justify-content: space-between;
    }}
    .brand-pill {{
      display: inline-flex;
      align-items: center;
      gap: 12px;
      background: #ffffff;
      border: 2px solid #e5e5e5;
      color: #171717;
      font-size: 25px;
      font-weight: 800;
      padding: 10px 22px;
      border-radius: 999px;
    }}
    .dot {{
      width: 12px;
      height: 12px;
      border-radius: 999px;
      background: #dc2626;
    }}
    .counter-pill {{
      background: #171717;
      color: #ffffff;
      font-size: 25px;
      font-weight: 800;
      padding: 10px 22px;
      border-radius: 999px;
    }}
    .card-stage {{
      flex: 1;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 20px 0;
    }}
    .card-shot {{
      width: 820px;
      max-height: 1080px;
      object-fit: contain;
      border-radius: 24px;
    }}
    .bottom-bar {{
      border-top: 2px solid #e5e5e5;
      padding-top: 20px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      font-size: 26px;
      color: #525252;
      font-weight: 600;
    }}
    .bottom-bar strong {{
      color: #171717;
      font-weight: 800;
    }}
  </style>
  <div class="slide">
    <div class="top-bar">
      <span class="brand-pill"><span class="dot"></span>UrgentPaws Live Feed</span>
      <span class="counter-pill">{index} of {total}</span>
    </div>
    <div class="card-stage">
      <img class="card-shot" src="data:image/png;base64,{card_b64}" alt="UrgentPaws Dog Card" />
    </div>
    <div class="bottom-bar">
      <span>Search ID at <strong>urgentpaws.org</strong></span>
      <span>Swipe &rarr;</span>
    </div>
  </div>
""", bg_color="#f5f5f4")


def build_fallback_dog_html(dog: dict, index: int, total: int) -> str:
    """Fallback 4:5 card renderer if a live browser card screenshot could not be captured."""
    aid = (dog.get("animal_id") or "").strip()
    display_name, is_fallback_name = extract_display_name(dog)
    shelter = clean_shelter_label(dog.get("shelter") or "", dog.get("city") or "", aid)
    badge = dog.get("deadline_or_urgency") or "URGENT DEADLINE"
    needs = "Rescue Only" if dog.get("is_rescue_only") else "Foster / Adopt"
    labels = [x for x in (dog.get("placement_labels") or [])[:1]]
    photo = (dog.get("photo_url") or "").strip()
    meta = ", ".join(
        html.escape(x)
        for x in [dog.get("breed", ""), dog.get("age", ""), dog.get("size", "")]
        if x
    )

    img_html = (
        f'<img class="fg-dog" src="{html.escape(photo)}" alt="{html.escape(display_name)}" />'
        if photo
        else '<div class="placeholder">Photo on Official Shelter Listing</div>'
    )

    return base_carousel_shell(f"""
  <style>
    .slide {{
      width: 1080px;
      height: 1350px;
      padding: 46px 56px 44px;
      background: #f5f5f4;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
    }}
    .card {{
      flex: 1;
      margin: 24px 0;
      background: #ffffff;
      border: 2px solid #e5e5e5;
      border-radius: 28px;
      overflow: hidden;
      display: flex;
      flex-direction: column;
    }}
    .media {{
      position: relative;
      height: 700px;
      background: #e5e5e5;
    }}
    .fg-dog {{
      width: 100%;
      height: 100%;
      object-fit: cover;
      object-position: center 20%;
    }}
    .placeholder {{
      height: 100%;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 30px;
      color: #525252;
    }}
    .badge {{
      position: absolute;
      top: 28px;
      left: 28px;
      background: #dc2626;
      color: #ffffff;
      font-size: 26px;
      font-weight: 900;
      padding: 12px 24px;
      border-radius: 999px;
      text-transform: uppercase;
    }}
    .body {{
      padding: 36px 40px;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }}
    .head {{
      display: flex;
      justify-content: space-between;
      align-items: baseline;
    }}
    .head h1 {{ font-size: 52px; font-weight: 900; }}
    .aid {{ font-size: 30px; font-weight: 700; color: #525252; font-family: monospace; }}
    .meta {{ font-size: 28px; color: #404040; font-weight: 600; }}
    .shelter {{ font-size: 27px; color: #525252; }}
    .pills {{ display: flex; gap: 14px; margin-top: 10px; }}
    .pill {{
      background: #fef2f2;
      border: 2px solid #fecaca;
      color: #991b1b;
      font-size: 25px;
      font-weight: 800;
      padding: 10px 20px;
      border-radius: 12px;
    }}
    .pill-neutral {{
      background: #f5f5f4;
      border: 2px solid #e5e5e5;
      color: #262626;
    }}
    .top-bar, .bottom-bar {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 26px;
      font-weight: 700;
    }}
    .counter-pill {{
      background: #171717;
      color: #fff;
      padding: 10px 22px;
      border-radius: 999px;
    }}
  </style>
  <div class="slide">
    <div class="top-bar">
      <span>UrgentPaws Live Feed</span>
      <span class="counter-pill">{index} of {total}</span>
    </div>
    <div class="card">
      <div class="media">
        {img_html}
        <span class="badge">{html.escape(badge)}</span>
      </div>
      <div class="body">
        <div class="head">
          <h1>{html.escape(display_name)}</h1>
          {f'<span class="aid">#{html.escape(aid)}</span>' if (aid and not is_fallback_name) else ''}
        </div>
        {f'<p class="meta">{meta}</p>' if meta else ''}
        <p class="shelter">{html.escape(shelter)}</p>
        <div class="pills">
          <span class="pill">{html.escape(needs)}</span>
          {''.join(f'<span class="pill pill-neutral">{html.escape(l)}</span>' for l in labels)}
        </div>
      </div>
    </div>
    <div class="bottom-bar">
      <span>Search ID at <strong>urgentpaws.org</strong></span>
      <span>Swipe &rarr;</span>
    </div>
  </div>
""", bg_color="#f5f5f4")


def build_carousel_cta_html() -> str:
    return base_carousel_shell("""
  <style>
    .cta-slide {
      width: 1080px;
      height: 1350px;
      padding: 64px 56px 68px;
      background: #0f172a;
      color: #ffffff;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
    }
    .badge {
      align-self: flex-start;
      background: rgba(220, 38, 38, 0.22);
      border: 2px solid #ef4444;
      color: #fecaca;
      font-size: 25px;
      font-weight: 800;
      padding: 10px 22px;
      border-radius: 999px;
      text-transform: uppercase;
    }
    h2 {
      font-size: 66px;
      font-weight: 900;
      line-height: 1.06;
      letter-spacing: -0.02em;
      margin-top: 22px;
    }
    .steps {
      margin-top: 28px;
      display: flex;
      flex-direction: column;
      gap: 20px;
    }
    .step {
      background: #1e293b;
      border: 1px solid rgba(255,255,255,0.14);
      border-radius: 20px;
      padding: 24px 28px;
    }
    .step strong {
      display: block;
      font-size: 31px;
      font-weight: 800;
      color: #ffffff;
      margin-bottom: 6px;
    }
    .step span {
      font-size: 25px;
      color: #cbd5e1;
      line-height: 1.35;
    }
    .url-box {
      background: #dc2626;
      border-radius: 22px;
      padding: 26px 32px;
      text-align: center;
      box-shadow: 0 14px 34px rgba(220, 38, 38, 0.35);
    }
    .url-box small {
      display: block;
      font-size: 25px;
      font-weight: 700;
      color: #fee2e2;
      margin-bottom: 6px;
    }
    .url-box strong {
      font-size: 46px;
      font-weight: 900;
      letter-spacing: -0.01em;
    }
  </style>
  <div class="cta-slide">
    <div>
      <span class="badge">Live Directory — Updated Every 3 Hours</span>
      <h2>How to Help Before Tomorrow's Deadline</h2>
      <div class="steps">
        <div class="step">
          <strong>1. Offer a 2-4 Week Foster or Walk In at Opening</strong>
          <span>Even "Rescue Only" dogs can be pulled when a temporary foster steps up first (partner rescues cover vet care), and open-intake dogs can be fostered or adopted directly at shelter opening.</span>
        </div>
        <div class="step">
          <strong>2. Tap "Foster / Pull Info" on Any Card</strong>
          <span>Get full shelter notes, 501(c)(3) rescue coordinator emails, and one-tap foster or pull messages at UrgentPaws.</span>
        </div>
        <div class="step">
          <strong>3. Share to Your Story or Tag a Local Rescue</strong>
          <span>One reshare tonight puts these dogs in front of local California fosters and rescue teams before morning cutoffs.</span>
        </div>
      </div>
    </div>
    <div class="url-box">
      <small>Search all California shelter systems free at</small>
      <strong>urgentpaws.org</strong>
    </div>
  </div>
""", bg_color="#0f172a")


def write_carousel_caption(dogs: list[dict]) -> None:
    tomorrow_short = (datetime.now(PT_TZ) + timedelta(days=1)).strftime("%a %b %d")
    dog_lines = []
    for i, d in enumerate(dogs, start=1):
        aid = (d.get("animal_id") or "").strip()
        display_name, is_fallback = extract_display_name(d)
        label = display_name if is_fallback else (f"{display_name} ({aid})" if aid else display_name)
        shelter = clean_shelter_label(d.get("shelter") or "", d.get("city") or "", aid)
        badge = d.get("deadline_or_urgency") or "Urgent"
        dog_uid = d.get("id") or aid
        link = f"https://www.urgentpaws.org/?dog={dog_uid}" if dog_uid else "https://www.urgentpaws.org"
        dog_lines.append(f"{i}. {label} — {shelter} [{badge}]\n   {link}")

    lines = [
        f"CALIFORNIA SHELTER DEADLINES FOR TOMORROW ({tomorrow_short}) — Can you offer a 2 to 4 week foster spot?",
        "",
        "Even 'Rescue Only' dogs can be pulled when a temporary foster steps up first (partner rescues typically cover vet care and supplies), while open-intake dogs can be fostered or adopted directly when shelter doors open tomorrow morning.",
        "",
        *dog_lines,
        "",
        "Tap the link in bio (urgentpaws.org) and hit 'Foster / Pull Info' on any dog for exact foster steps, full shelter notes, and 501(c)(3) rescue contacts — or share this post to your Story tonight.",
        "",
        "#FosterSavesLives #CaliforniaShelterDogs #UrgentDogs #AdoptDontShop #ShelterDogsOfInstagram",
    ]

    caption_text = "\n".join(lines) + "\n"
    with open("carousel_caption.txt", "w", encoding="utf-8") as f:
        f.write(caption_text)


def render_carousel_slides(dogs: list[dict], out_dir: str = OUTPUT_DIR, site_url: str = "") -> list[str]:
    os.makedirs(out_dir, exist_ok=True)
    for existing in os.listdir(out_dir):
        if existing.endswith(".png"):
            os.remove(os.path.join(out_dir, existing))

    base_url, local_server = resolve_site_base_url(site_url)
    saved_paths: list[str] = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            live_cards_b64 = capture_live_cards_png(browser, dogs, base_url)

            slides: list[tuple[str, str]] = [
                ("carousel_01_cover.png", build_carousel_cover_html(dogs)),
            ]
            for idx, dog in enumerate(dogs, start=1):
                uid = (dog.get("id") or dog.get("animal_id") or "").strip()
                card_b64 = live_cards_b64.get(uid, "")
                if card_b64:
                    slide_html = build_live_card_slide_html(card_b64, idx, len(dogs))
                else:
                    slide_html = build_fallback_dog_html(dog, idx, len(dogs))
                slides.append((f"carousel_{idx + 1:02d}_dog.png", slide_html))

            slides.append((f"carousel_{len(dogs) + 2:02d}_cta.png", build_carousel_cta_html()))

            slide_context = browser.new_context(
                viewport={"width": 1080, "height": 1350},
                device_scale_factor=1,
            )
            page = slide_context.new_page()

            for filename, slide_html in slides:
                page.set_content(slide_html, wait_until="networkidle", timeout=30000)
                png_path = os.path.join(out_dir, filename)
                page.screenshot(path=png_path, type="png")
                saved_paths.append(png_path)

            slide_context.close()
            browser.close()
    finally:
        if local_server:
            local_server.shutdown()

    print(f"Generated {len(saved_paths)} 4:5 carousel slides in {out_dir}/", flush=True)
    return saved_paths


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate 10-dog 4:5 Instagram Carousel targeting next-day euth deadlines")
    parser.add_argument(
        "--count",
        type=int,
        default=DEFAULT_DOG_COUNT,
        help="Number of dogs to include in the carousel (default: 10)",
    )
    parser.add_argument(
        "--exclude-reel",
        action="store_true",
        help="Skip dogs already featured in the latest Reel so the carousel covers additional deadline dogs",
    )
    parser.add_argument(
        "--include-today",
        action="store_true",
        help="Include same-day deadline dogs even when running after 5:00 PM PT",
    )
    parser.add_argument(
        "--ids",
        default="",
        help="Optional comma-separated dog IDs (e.g. laas-a2082171,stanislaus-a615933)",
    )
    parser.add_argument(
        "--site-url",
        default="",
        help="Optional base URL to capture live cards from (defaults to local index.html/dogs.json if present, else https://www.urgentpaws.org)",
    )
    args = parser.parse_args()

    exclude_ids = get_recent_reel_ids(limit=5) if args.exclude_reel else set()

    if args.ids.strip():
        requested = [x.strip() for x in args.ids.split(",") if x.strip()]
        dogs = load_dogs_by_ids(requested)
        if len(dogs) < args.count:
            existing = {d.get("id") or d.get("animal_id") or "" for d in dogs} | exclude_ids
            dogs.extend(
                select_carousel_dogs(
                    count=args.count - len(dogs),
                    exclude_ids=existing,
                    include_today=args.include_today,
                )
            )
    else:
        dogs = select_carousel_dogs(
            count=args.count,
            exclude_ids=exclude_ids,
            include_today=args.include_today,
        )

    render_carousel_slides(dogs, out_dir=OUTPUT_DIR, site_url=args.site_url)
    write_carousel_caption(dogs)
    names = [extract_display_name(d)[0] for d in dogs]
    print(f"Generated 4:5 carousel featuring {len(dogs)} dogs: {', '.join(names)}", flush=True)


if __name__ == "__main__":
    main()
