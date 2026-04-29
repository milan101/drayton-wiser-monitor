# Security

This app talks to a Drayton Wiser Heat Hub using the local hub secret. Treat that secret like a password.

## Do Not Commit Secrets

Never commit `.env` or any file containing `WISER_SECRET`. The repository ignores `.env` by default.

## Do Not Expose Publicly

The default server command binds to `127.0.0.1`, which means it is only reachable from the same computer:

```powershell
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Do not port-forward this app from your router to the public internet. If you need remote access, use a private VPN-style tool such as Tailscale, and only from devices you trust.

## Controls

Heating controls are disabled unless `WISER_ENABLE_CONTROL=true`. Only enable controls on a trusted local machine.

