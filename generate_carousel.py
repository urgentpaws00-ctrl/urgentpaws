import argparse
import html
import json
import os
import re
from datetime import datetime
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


def get_latest_reel_dogs(count: int = 5) -> list[dict]:
    """Loads valid, active dogs with real photos from the latest Reel and backfills any dropped slots."""
    valid_dogs: list[dict] = []

    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                hist = json.load(f)
            recent_ids = (hist.get("dog_ids") or [])[-count:]
            candidates = load_dogs_by_ids(recent_ids)
            for d in candidates:
                days_away = parse_deadline_days_away(d)
                if is_deadline_expired(d, days_away):
                    continue
                if not has_real_photo(d):
                    continue
                if not is_listing_still_active(d):
                    continue
                valid_dogs.append(d)
        except Exception:
            pass

    if len(valid_dogs) < count:
        existing = {d.get("id") or d.get("animal_id") or "" for d in valid_dogs}
        backfill = select_reel_dogs(count=count - len(valid_dogs), exclude_ids=existing)
        valid_dogs.extend(backfill)

    return valid_dogs[:count]


def base_carousel_shell(body_html: str) -> str:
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


def build_carousel_cover_html(dogs: list[dict]) -> str:
    today_label = datetime.now(PT_TZ).strftime("%b %d, %Y")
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
    region_line = " • ".join(regions[:4]) if regions else "California Municipal Shelters"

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
      font-size: 76px;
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
      <span class="pill-red">CALIFORNIA RED LIST</span>
      <span class="pill-date">{html.escape(today_label)}</span>
    </div>
    <div class="hero-copy">
      <div class="kicker">2-4 Week Fosters &amp; Rescues Needed</div>
      <h1>{len(dogs)} Urgent Shelter Dogs Need Help Now</h1>
      <p class="sub">{html.escape(region_line)}</p>
      <div class="cta-bar">
        <span>Swipe for IDs, deadlines &amp; shelters</span>
        <span>&rarr;</span>
      </div>
    </div>
  </div>
""")


def build_carousel_dog_html(dog: dict, index: int, total: int) -> str:
    aid = (dog.get("animal_id") or "").strip()
    display_name, is_fallback_name = extract_display_name(dog)

    shelter = clean_shelter_label(dog.get("shelter") or "", dog.get("city") or "", aid)
    badge = dog.get("deadline_or_urgency") or "URGENT DEADLINE"
    needs = dog.get("needs_type") or "Rescue Pull, Foster, or Adopt"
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

    return base_carousel_shell(f"""
  <style>
    .stage {{
      position: relative;
      width: 1080px;
      height: 1350px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      background: #0f172a;
    }}
    .photo-box {{
      position: relative;
      width: 1080px;
      height: 760px;
      overflow: hidden;
      background: #0f172a;
      flex-shrink: 0;
    }}
    .photo-box img.bg-blur {{
      position: absolute;
      inset: -40px;
      width: calc(100% + 80px);
      height: calc(100% + 80px);
      object-fit: cover;
      filter: blur(26px) brightness(0.45) saturate(0.9);
      transform: scale(1.1);
    }}
    .fg-frame {{
      position: relative;
      z-index: 2;
      width: 1080px;
      height: 760px;
      display: flex;
      align-items: center;
      justify-content: center;
    }}
    .photo-box img.fg-dog {{
      width: 100%;
      height: 100%;
      object-fit: contain;
      object-position: center center;
    }}
    .placeholder {{
      width: 100%;
      height: 100%;
      display: flex;
      align-items: center;
      justify-content: center;
      color: #cbd5e1;
      font-size: 32px;
      font-weight: 600;
    }}
    .top-overlay {{
      position: absolute;
      top: 0;
      left: 0;
      right: 0;
      z-index: 10;
      padding: 36px 40px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
    }}
    .urgent-pill {{
      background: #dc2626;
      color: #ffffff;
      font-size: 25px;
      font-weight: 900;
      letter-spacing: 0.04em;
      text-transform: uppercase;
      padding: 12px 24px;
      border-radius: 999px;
      box-shadow: 0 6px 20px rgba(0,0,0,0.4);
    }}
    .counter-pill {{
      background: rgba(15, 23, 42, 0.82);
      border: 2px solid rgba(255,255,255,0.28);
      color: #f8fafc;
      font-size: 25px;
      font-weight: 800;
      padding: 10px 22px;
      border-radius: 999px;
      flex-shrink: 0;
    }}
    .bottom-card {{
      flex: 1;
      background: #0f172a;
      padding: 38px 48px 36px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
    }}
    .name-row {{
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: 18px;
    }}
    .name-row h1 {{
      font-size: 56px;
      font-weight: 900;
      line-height: 1.06;
      letter-spacing: -0.02em;
      color: #ffffff;
    }}
    .aid {{
      font-size: 32px;
      font-weight: 800;
      color: #93c5fd;
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      flex-shrink: 0;
    }}
    .shelter {{
      margin-top: 8px;
      font-size: 31px;
      font-weight: 700;
      color: #f8fafc;
    }}
    .meta {{
      margin-top: 6px;
      font-size: 27px;
      color: #cbd5e1;
      font-weight: 500;
    }}
    .needs-box {{
      margin-top: 18px;
      display: inline-block;
      background: rgba(220, 38, 38, 0.16);
      border: 2px solid #ef4444;
      color: #fecaca;
      font-size: 26px;
      font-weight: 800;
      padding: 10px 20px;
      border-radius: 12px;
    }}
    .note {{
      margin-top: 14px;
      font-size: 25px;
      color: #e2e8f0;
      line-height: 1.35;
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
      overflow: hidden;
    }}
    .bottom-bar {{
      border-top: 1px solid rgba(255,255,255,0.12);
      padding-top: 20px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      font-size: 25px;
      color: #cbd5e1;
    }}
    .bottom-bar strong {{
      color: #ffffff;
      font-weight: 800;
    }}
  </style>
  <div class="stage">
    <div class="photo-box">
      {img_html}
      <header class="top-overlay">
        <span class="urgent-pill">{html.escape(badge)}</span>
        <span class="counter-pill">{index} of {total}</span>
      </header>
    </div>
    <section class="bottom-card">
      <div>
        <div class="name-row">
          <h1>{html.escape(display_name)}</h1>
          {f'<span class="aid">#{html.escape(aid)}</span>' if (aid and not is_fallback_name) else ''}
        </div>
        <p class="shelter">{html.escape(shelter)}</p>
        {f'<p class="meta">{meta}</p>' if meta else ''}
        <div class="needs-box">{html.escape(needs)}</div>
        {f'<p class="note">{html.escape(raw_note)}</p>' if raw_note else ''}
      </div>
      <div class="bottom-bar">
        <span>Search ID at <strong>urgentpaws.org</strong></span>
        <span>Swipe &rarr;</span>
      </div>
    </section>
  </div>
""")


def build_carousel_cta_html() -> str:
    return base_carousel_shell("""
  <style>
    .cta-slide {
      width: 1080px;
      height: 1350px;
      padding: 64px 56px 68px;
      background: #0f172a;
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
      <span class="badge">Live Directory • Updated Every 3 Hours</span>
      <h2>How to Save One of These Dogs Today</h2>
      <div class="steps">
        <div class="step">
          <strong>1. Offer a 2-4 Week Foster or Direct Adoption</strong>
          <span>Even "Rescue Only" dogs can be pulled when a temporary foster steps up first (partner rescues cover vet care), and open-intake dogs can be adopted directly at the shelter.</span>
        </div>
        <div class="step">
          <strong>2. Tap "Foster / Pull Info" on Any Card</strong>
          <span>Get 501(c)(3) rescue coordinator emails, direct shelter links, and one-tap foster or pull messages at UrgentPaws.</span>
        </div>
        <div class="step">
          <strong>3. Share to Your Story or Tag a Local Rescue</strong>
          <span>One reshare puts these dogs in front of local California fosters and rescue teams before deadlines pass.</span>
        </div>
      </div>
    </div>
    <div class="url-box">
      <small>Search all California shelter systems free at</small>
      <strong>urgentpaws.org</strong>
    </div>
  </div>
""")


def write_carousel_caption(dogs: list[dict]) -> None:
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

    lines = [
        f"🚨 CALIFORNIA URGENT SHELTER LIST ({today_short}) - Can you offer a 2 to 4 week foster spot?",
        "",
        "Even 'Rescue Only' dogs can be pulled when a temporary foster steps up first (partner rescues typically cover vet care and supplies), while open-intake dogs can also be fostered or adopted directly through the shelter.",
        "",
        *dog_lines,
        "",
        "Tap the link in bio (urgentpaws.org) and hit 'Foster / Pull Info' on any dog for exact foster steps, 501(c)(3) rescue contacts, or direct shelter links - or share this post to your Story.",
        "",
        "#FosterSavesLives #CaliforniaShelterDogs #UrgentDogs #AdoptDontShop #ShelterDogsOfInstagram",
    ]

    caption_text = "\n".join(lines) + "\n"
    with open("carousel_caption.txt", "w", encoding="utf-8") as f:
        f.write(caption_text)


def render_carousel_slides(dogs: list[dict], out_dir: str = OUTPUT_DIR) -> list[str]:
    os.makedirs(out_dir, exist_ok=True)
    for existing in os.listdir(out_dir):
        if existing.endswith(".png"):
            os.remove(os.path.join(out_dir, existing))

    slides: list[tuple[str, str]] = [
        ("carousel_01_cover.png", build_carousel_cover_html(dogs)),
    ]
    for idx, dog in enumerate(dogs, start=1):
        slides.append((f"carousel_{idx + 1:02d}_dog.png", build_carousel_dog_html(dog, idx, len(dogs))))
    slides.append((f"carousel_{len(dogs) + 2:02d}_cta.png", build_carousel_cta_html()))

    saved_paths: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1080, "height": 1350},
            device_scale_factor=1,
        )
        page = context.new_page()

        for filename, slide_html in slides:
            page.set_content(slide_html, wait_until="networkidle", timeout=30000)
            png_path = os.path.join(out_dir, filename)
            page.screenshot(path=png_path, type="png")
            saved_paths.append(png_path)

        context.close()
        browser.close()

    print(f"Generated {len(saved_paths)} 4:5 carousel slides in {out_dir}/", flush=True)
    return saved_paths


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate 4:5 Instagram Carousel slides and caption")
    parser.add_argument(
        "--from-reel",
        action="store_true",
        help="Use the exact 5 dogs from the most recent Reel instead of selecting a new batch",
    )
    parser.add_argument(
        "--ids",
        default="",
        help="Optional comma-separated dog IDs (e.g. stanislaus-a615933,sj-acs-a1417398)",
    )
    args = parser.parse_args()

    if args.ids.strip():
        requested = [x.strip() for x in args.ids.split(",") if x.strip()]
        dogs = load_dogs_by_ids(requested)
        if len(dogs) < 5:
            existing = {d.get("id") or d.get("animal_id") or "" for d in dogs}
            dogs.extend(select_reel_dogs(count=5 - len(dogs), exclude_ids=existing))
    elif args.from_reel:
        dogs = get_latest_reel_dogs(count=5)
    else:
        dogs = select_reel_dogs(count=5)

    render_carousel_slides(dogs, out_dir=OUTPUT_DIR)
    write_carousel_caption(dogs)
    names = [extract_display_name(d)[0] for d in dogs]
    print(f"Generated 4:5 carousel featuring: {', '.join(names)}", flush=True)


if __name__ == "__main__":
    main()
