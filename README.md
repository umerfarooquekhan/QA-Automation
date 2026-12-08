# qa_platform

Phase 1: explore a website and generate test cases. Phase 2: execute them.
Built step by step; see the plan in the chat.

## Setup (Python 3.13)
    python -m venv .venv
    # Windows PowerShell: .venv\Scripts\Activate.ps1   |   macOS/Linux: source .venv/bin/activate
    pip install -r requirements.txt
    copy .env.example .env        # macOS/Linux: cp .env.example .env
    # put DEEPSEEK_API_KEY in .env

## Step 1 check
    python scripts/test_llm.py
