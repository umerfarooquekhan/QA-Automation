"""Vision check: python scripts/test_vision.py <url-or-image-file> [--model deepseek-flash] [--tiles 3]

Does your DeepSeek key accept images? Sends screenshot(s) of a page (or an image file) and asks the model
to list what a QA engineer can see. Prints the answer, token usage and the screenshots' paths.
Nothing is changed in the project; it only reads .env and writes to data/vision_test/.
"""
import argparse
import base64
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import DATA_DIR, load_llm_settings  # noqa: E402
from openai import OpenAI  # noqa: E402

PROMPT = (
    "You are a QA engineer. These are screenshots of ONE web page, top to bottom. List ONLY what you can see: "
    "page title/heading, form fields with their labels, buttons, links, tables, images/icons without text. "
    "Do not guess behaviour or invent anything that is not visible. Answer as a short JSON object with keys "
    "'visible_elements' (list) and 'unclear' (list of things you could not read or identify)."
)


def take_tiles(url: str, n: int, out_dir: Path) -> list[Path]:
    from playwright.sync_api import sync_playwright
    paths = []
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        page = b.new_page(viewport={"width": 1280, "height": 800})
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(1500)
        total = page.evaluate("document.documentElement.scrollHeight")
        y = 0
        for i in range(n):
            page.evaluate(f"window.scrollTo(0, {y})")
            page.wait_for_timeout(600)
            p = out_dir / f"tile_{i + 1}.png"
            page.screenshot(path=str(p))
            paths.append(p)
            y += int(800 * 0.85)
            if y >= total:
                break
        b.close()
    return paths


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("source", help="page URL or path to an image file")
    ap.add_argument("--model", default=os.getenv("DEEPSEEK_VISION_MODEL", "deepseek-flash"))
    ap.add_argument("--tiles", type=int, default=3)
    a = ap.parse_args()

    out_dir = DATA_DIR / "vision_test"
    out_dir.mkdir(parents=True, exist_ok=True)
    images = [Path(a.source)] if Path(a.source).is_file() else take_tiles(a.source, a.tiles, out_dir)
    print(f"{len(images)} image(s): " + ", ".join(str(p) for p in images))

    s = load_llm_settings()
    client = OpenAI(api_key=s.api_key, base_url=s.base_url, timeout=s.timeout_s, max_retries=1)
    content = [{"type": "text", "text": PROMPT}]
    for p in images:
        mime = "image/jpeg" if p.suffix.lower() in (".jpg", ".jpeg") else "image/png"
        b64 = base64.b64encode(p.read_bytes()).decode()
        content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})

    t0 = time.time()
    try:
        r = client.chat.completions.create(
            model=a.model, messages=[{"role": "user", "content": content}], max_tokens=1500,
            extra_body={"thinking": {"type": "disabled"}},
        )
    except Exception as exc:
        print(f"\nFAILED with model {a.model!r}: {exc}")
        print("-> image input not accepted by this model/key. Try --model deepseek-v4-flash-vision-exp")
        return
    print(f"\nOK in {time.time() - t0:.1f}s  model={a.model}  usage={r.usage}")
    print("-" * 60)
    print(r.choices[0].message.content)


if __name__ == "__main__":
    main()