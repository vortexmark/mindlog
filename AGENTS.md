# MindLog (older version): map

Read this file first, then open only the files you need.

**What it is:** The smaller, earlier MindLog app. Newer work happens in a separate repo.

## Where to look

| To work on | Go to |
|---|---|
| API and analysis | `main.py`, `mindlog_core.py` |
| Web page | `static/index.html` |
| Tips and helplines | `reflections.py` |
| Storage | `store.py` |
| Model | `mindlog_model.joblib` |

## Run

`pip install -r requirements.txt`, then `uvicorn main:app --reload`.

## Keep in mind

- Check which version is meant before changing anything here.
- Keep keys out of the code. Check for leaked secrets before every launch.
- Update this map when files move.
