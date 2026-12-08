"""Step 1 check: python scripts/test_llm.py  (run from the project root)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.llm_client import LLMClient  # noqa: E402


def main() -> None:
    llm = LLMClient()
    print(f"Base URL : {llm.settings.base_url}")
    print(f"Models   : main={llm.settings.main_model} | light={llm.settings.light_model}")

    out = llm.chat_json(
        [{"role": "user", "content": 'Return JSON: {"status": "ok", "sum_2_plus_3": <number>}'}],
        model=llm.settings.light_model,
    )
    print("JSON reply:", out)
    assert out.get("status") == "ok", "unexpected reply"
    print(f"Usage    : {llm.usage}")
    print("Step 1 OK")


if __name__ == "__main__":
    main()
