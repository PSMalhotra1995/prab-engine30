
# PRAB Engine v30 — CUH Neurosurgery (Locked Rules)

**v30 key change:** a **hard deterministic filter** strips any model-added “Missing Information Required” section
unless the engine’s trigger logic explicitly decides to show it. This prevents hallucinated lists in benign cases.

Also included:
- Strict suppression of missing-info unless decision-changing triggers (operative, infection, CES).
- Age + Sex enforced on first line (e.g., `78F`).
- Guaranteed blank line after **Imaging summary**; newline normalization for `\n` and `
`.
- Triage line only with plan → `Triage Status – 🔴/🟠/🟢`.
- Header styling with embedded logo.

## Run
```bash
pip install -r requirements.txt
streamlit run streamlit_app.py
```
