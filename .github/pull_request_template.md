## Summary
Describe what changed and why.

## Type of Change
- [ ] Bug fix
- [ ] Multimodal routing / GTFS enhancement
- [ ] Live telemetry / ETA update
- [ ] UI / MapLibre / PWA improvement
- [ ] Documentation / DevOps / CI

## Verification Checklist
- [ ] `python -m compileall -q backend pipeline server tests` passed
- [ ] `node --check` passed on modified JS files (`web/*.js`, `assets/busmap/*.js`)
- [ ] Offline `pytest` suite passed
- [ ] Tested on Desktop and Mobile viewport (no horizontal overflow or console errors)
- [ ] Zero fabricated GPS/schedule/fare values and no secrets or API keys committed
