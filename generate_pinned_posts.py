import json
import os
from playwright.sync_api import sync_playwright

OUT_DIR = "pinned_assets"
SITE_URL = "https://www.urgentpaws.org"
os.makedirs(OUT_DIR, exist_ok=True)

# Update these two selectors if your index.html uses different class names or IDs
FILTER_SELECTOR = "#filters, .filter-bar, .controls, header"
CARD_SELECTOR = ".dog-card, .card, article"


def get_sample_dog_id() -> str:
    """Finds one active dog ID from dogs.json for the deep-link screenshot."""
    if os.path.exists("dogs.json"):
        try:
            with open("dogs.json", "r", encoding="utf-8") as f:
                dogs = json.load(f)
            for d in dogs:
                uid = d.get("id") or d.get("animal_id")
                if uid and (d.get("photo_url") or "").startswith("http"):
                    return str(uid)
        except Exception:
            pass
    return ""


def wrap_text_slide(kicker: str, headline: str, body: str, box_text: str, footer_left: str) -> str:
    box_html = f'<div class="box">{box_text}</div>' if box_text else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      width: 1080px;
      height: 1350px;
      overflow: hidden;
      background: #0f172a;
      color: #ffffff;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      padding: 88px 72px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
    }}
    .pill {{
      align-self: flex-start;
      background: rgba(220, 38, 38, 0.22);
      border: 2px solid #ef4444;
      color: #fecaca;
      font-size: 25px;
      font-weight: 800;
      padding: 12px 24px;
      border-radius: 999px;
      text-transform: uppercase;
      letter-spacing: 0.03em;
    }}
    h1 {{
      font-size: 72px;
      font-weight: 900;
      line-height: 1.08;
      letter-spacing: -0.02em;
      margin-top: 28px;
    }}
    p {{
      font-size: 35px;
      line-height: 1.42;
      color: #cbd5e1;
      margin-top: 28px;
    }}
    .box {{
      background: #1e293b;
      border: 1px solid rgba(255,255,255,0.14);
      border-radius: 24px;
      padding: 36px;
      margin-top: 34px;
      font-size: 32px;
      line-height: 1.42;
      color: #f8fafc;
    }}
    .footer {{
      background: #dc2626;
      border-radius: 20px;
      padding: 24px 32px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 30px;
      font-weight: 900;
    }}
  </style>
</head>
<body>
  <div>
    <span class="pill">{kicker}</span>
    <h1>{headline}</h1>
    <p>{body}</p>
    {box_html}
  </div>
  <div class="footer">
    <span>{footer_left}</span>
    <span>urgentpaws.org</span>
  </div>
</body>
</html>
"""


def wrap_screenshot_slide(kicker: str, headline: str, body: str, img_filename: str, footer_left: str) -> str:
    img_abs = os.path.abspath(os.path.join(OUT_DIR, img_filename))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      width: 1080px;
      height: 1350px;
      overflow: hidden;
      background: #0f172a;
      color: #ffffff;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      padding: 72px 64px;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
    }}
    .pill {{
      align-self: flex-start;
      background: rgba(220, 38, 38, 0.22);
      border: 2px solid #ef4444;
      color: #fecaca;
      font-size: 24px;
      font-weight: 800;
      padding: 10px 22px;
      border-radius: 999px;
      text-transform: uppercase;
      letter-spacing: 0.03em;
    }}
    h1 {{
      font-size: 62px;
      font-weight: 900;
      line-height: 1.08;
      letter-spacing: -0.02em;
      margin-top: 22px;
    }}
    p {{
      font-size: 31px;
      line-height: 1.38;
      color: #cbd5e1;
      margin-top: 16px;
    }}
    .shot-frame {{
      margin: 28px 0;
      flex: 1;
      background: #1e293b;
      border: 2px solid rgba(255,255,255,0.16);
      border-radius: 26px;
      padding: 24px;
      display: flex;
      align-items: center;
      justify-content: center;
      overflow: hidden;
      box-shadow: 0 20px 45px rgba(0,0,0,0.45);
    }}
    .shot-frame img {{
      max-width: 100%;
      max-height: 100%;
      object-fit: contain;
      border-radius: 14px;
    }}
    .footer {{
      background: #dc2626;
      border-radius: 18px;
      padding: 20px 28px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 28px;
      font-weight: 900;
    }}
  </style>
</head>
<body>
  <div>
    <span class="pill">{kicker}</span>
    <h1>{headline}</h1>
    <p>{body}</p>
  </div>
  <div class="shot-frame">
    <img src="file://{img_abs}" alt="" />
  </div>
  <div class="footer">
    <span>{footer_left}</span>
    <span>urgentpaws.org</span>
  </div>
</body>
</html>
"""


TEXT_SLIDES = [
    # Pinned Post 1 (Top-Right): Mission & What the Site Does
    (
        "post1_01_mission.png",
        wrap_text_slide(
            kicker="California Shelter Directory",
            headline="Every California shelter red list in one place",
            body="County shelter websites are hard to search and bury urgent euthanasia deadlines.",
            box_text="UrgentPaws pulls active red-list dogs across California onto one fast page. It updates every 3 hours with no ads and no signups.",
            footer_left="Foster, adopt, or tag a rescue",
        ),
    ),
    # Pinned Post 2 Cover (Top-Center): How to Use UrgentPaws
    (
        "post2_01_cover.png",
        wrap_text_slide(
            kicker="How It Works",
            headline="How to find and help an urgent dog in 30 seconds",
            body="Use the filters, copy exact Animal IDs, and share direct dog links straight from your phone.",
            box_text="Swipe through to see how the site works and how to share a dog before their deadline.",
            footer_left="Swipe for walkthrough",
        ),
    ),
    # Pinned Post 3 (Top-Left): For Volunteer Networkers & Rescues
    (
        "post3_01_cover.png",
        wrap_text_slide(
            kicker="For Networkers and Rescues",
            headline="Volunteer networkers: use UrgentPaws for your Story links",
            body="Pair your kennel videos with direct links so fosters and rescues get the pull details right away.",
            box_text="",
            footer_left="Swipe for direct link format",
        ),
    ),
    (
        "post3_02_problem.png",
        wrap_text_slide(
            kicker="Simpler Link Sharing",
            headline="Stop updating your bio links ten times a day",
            body="Every dog on UrgentPaws already has a permanent link you can paste into an Instagram Story.",
            box_text="Use urgentpaws.org/?dog=ID to send people straight to that dog's card with their Animal ID, shelter location, and live status.",
            footer_left="Direct links built in",
        ),
    ),
    (
        "post3_03_cta.png",
        wrap_text_slide(
            kicker="Built With Shelter Advocates",
            headline="Free to use and updated every 3 hours",
            body="There are no ads or paywalls, and expired listings drop off automatically. Send a DM if you want us to add a shelter or feature.",
            box_text="",
            footer_left="DMs open for rescues and networkers",
        ),
    ),
]


CAPTIONS_TEXT = """=== PINNED POST 1 (Publish first, pin to top-right) ===
California shelters post urgent euthanasia lists across dozens of separate county websites, which makes it way too hard for fosters, adopters, and rescues to find dogs running out of time.

UrgentPaws puts active California red-list dogs on one fast page that updates every 3 hours. It is completely free, requires no signup, and links straight to the official shelter record for every dog.

Tap the link in bio or go to urgentpaws.org to see today's list.

#UrgentPaws #CaliforniaShelterDogs #FosterSavesLives #RescueDogsOfInstagram #LAAnimalServices #RiversideShelterDogs

============================================================

=== PINNED POST 2 (Publish second, pin to top-center) ===
New to @urgentpaws? Here is how to use urgentpaws.org to find and share at-risk California shelter dogs fast:

1. Filter by shelter, breed, or status (Rescue Only vs. Foster Needed)
2. Tap Copy ID to grab the exact Animal ID for rescue pull emails
3. Share direct single-dog links (urgentpaws.org/?dog=ID) to your Instagram Story
4. Click through to the official shelter listing to check live status

Save this post so you have it next time you want to share an urgent dog.

#CaliforniaRescue #ShelterDogs #FosterDog #AdoptDontShop #DogRescue

============================================================

=== PINNED POST 3 (Publish third, pin to top-left) ===
If you network urgent dogs at Riverside, Devore, LAAS, Downey, or across NorCal, thank you for the kennel videos and advocacy work you put in every day.

You can link directly to any dog's live card on UrgentPaws using urgentpaws.org/?dog=ID. That gives potential fosters and 501(c)(3) rescue coordinators the exact Animal ID, shelter details, and official listing link in one tap.

Send @urgentpaws a DM anytime if there is a shelter or feature that would help you get more dogs pulled.

#ShelterNetworkers #CaliforniaRescues #DevoreShelterDogs #DowneyShelterDogs #LancasterShelterDogs #SaveShelterDogs
"""


def main() -> None:
    sample_id = get_sample_dog_id()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        # 1. Capture live mobile crops from urgentpaws.org for Post 2
        m_ctx = browser.new_context(
            viewport={"width": 430, "height": 932},
            device_scale_factor=2.5,
            is_mobile=True,
        )
        m_page = m_ctx.new_page()
        m_page.goto(SITE_URL, wait_until="networkidle", timeout=30000)
        m_page.wait_for_timeout(1500)

        filter_loc = m_page.locator(FILTER_SELECTOR).first
        filter_crop = os.path.join(OUT_DIR, "_raw_crop_filters.png")
        if filter_loc.count() > 0:
            filter_loc.screenshot(path=filter_crop, animations="disabled")
        else:
            m_page.screenshot(path=filter_crop, clip={"x": 0, "y": 0, "width": 430, "height": 340})

        card_loc = m_page.locator(CARD_SELECTOR).first
        card_crop = os.path.join(OUT_DIR, "_raw_crop_card.png")
        if card_loc.count() > 0:
            card_loc.scroll_into_view_if_needed()
            card_loc.screenshot(path=card_crop, animations="disabled")
        else:
            m_page.screenshot(path=card_crop, clip={"x": 0, "y": 320, "width": 430, "height": 560})

        deeplink_crop = os.path.join(OUT_DIR, "_raw_crop_deeplink.png")
        target_url = f"{SITE_URL}/?dog={sample_id}" if sample_id else SITE_URL
        m_page.goto(target_url, wait_until="networkidle", timeout=30000)
        m_page.wait_for_timeout(1500)
        m_page.screenshot(path=deeplink_crop, clip={"x": 0, "y": 0, "width": 430, "height": 680})
        m_ctx.close()

        # 2. Build all finished 1080x1350 slides for Posts 1, 2, and 3
        screenshot_slides = [
            (
                "post2_02_filters.png",
                wrap_screenshot_slide(
                    kicker="Step 1",
                    headline="Filter by shelter, breed, or status",
                    body="Narrow down by county, shelter, breed, or Foster Needed vs. Rescue Only status.",
                    img_filename="_raw_crop_filters.png",
                    footer_left="Updated every 3 hours",
                ),
            ),
            (
                "post2_03_card.png",
                wrap_screenshot_slide(
                    kicker="Step 2",
                    headline="Copy exact Animal IDs and shelter links",
                    body="Grab the exact A# ID in one tap for pull emails or open the official shelter page.",
                    img_filename="_raw_crop_card.png",
                    footer_left="No ads and no signups",
                ),
            ),
            (
                "post2_04_deeplink.png",
                wrap_screenshot_slide(
                    kicker="Step 3",
                    headline="Share single-dog links to your Story",
                    body="Every dog gets a direct urgentpaws.org/?dog=ID link that opens right on their card.",
                    img_filename="_raw_crop_deeplink.png",
                    footer_left="Expired listings drop off automatically",
                ),
            ),
        ]

        s_ctx = browser.new_context(viewport={"width": 1080, "height": 1350}, device_scale_factor=1)
        s_page = s_ctx.new_page()

        for filename, slide_html in TEXT_SLIDES + screenshot_slides:
            tmp_html = os.path.abspath(os.path.join(OUT_DIR, f"_{filename}.html"))
            with open(tmp_html, "w", encoding="utf-8") as f:
                f.write(slide_html)
            s_page.goto(f"file://{tmp_html}", wait_until="load")
            s_page.screenshot(path=os.path.join(OUT_DIR, filename), type="png")
            os.remove(tmp_html)

        s_ctx.close()
        browser.close()

    # Clean up intermediate raw screenshot crops
    for raw_name in ("_raw_crop_filters.png", "_raw_crop_card.png", "_raw_crop_deeplink.png"):
        raw_path = os.path.join(OUT_DIR, raw_name)
        if os.path.exists(raw_path):
            os.remove(raw_path)

    captions_path = os.path.join(OUT_DIR, "pinned_posts_captions.txt")
    with open(captions_path, "w", encoding="utf-8") as f:
        f.write(CAPTIONS_TEXT.strip() + "\n")

    print(f"Generated all 8 slides and captions in ./{OUT_DIR}/")


if __name__ == "__main__":
    main()
