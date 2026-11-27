# Twilio WhatsApp webhook — Tiffin FAQ bot

Ready-to-deploy webhook for Ashish's tiffin business. Answers the two fixed questions from the demo bot (`demo-faq-bot`): weekly menu and standard tiffin prices, plus delivery / ordering FAQs.

## How it works
- Twilio POSTs an incoming WhatsApp message to `POST /whatsapp` (form-encoded `Body`, `From`, `To`).
- The app replies with TwiML XML. No Twilio REST API call is needed for auto-replies, so no Account SID / Auth Token is stored in Muse.
- Sample data is in `app.py` (`MENU`, `PRICING`). Swap it for the real menu/prices when ready.

## Test locally
```sh
pip install -r requirements.txt
python app.py
# in another terminal:
curl -X POST http://127.0.0.1:3000/whatsapp -d "Body=What are the tiffin prices?"
curl -X POST http://127.0.0.1:3000/whatsapp -d "Body=What is the menu for this week?"
curl http://127.0.0.1:3000/health
```

## Connect in Twilio Console
1. Deploy this app to a public HTTPS URL (see Render steps below).
2. In Twilio Console > Messaging > Try WhatsApp > Sandbox settings (or WhatsApp senders > your sender), set **When a message comes in** to:
   `https://YOUR-PUBLIC-URL/whatsapp` — method POST — Save.
3. From your phone, send a WhatsApp message to the Sandbox / sender number, e.g. “menu” or “prices”, and check the auto-reply.

## Deploy on Render (free)
1. Push these files to GitHub: `app.py`, `requirements.txt`, `render.yaml` (and this README).
   - On GitHub: New repository > name it `tiffin-whatsapp-webhook` > Upload files.
2. Go to [render.com](https://render.com) > Sign up / log in > **New +** > **Web Service**.
3. Connect GitHub, pick the `tiffin-whatsapp-webhook` repo.
4. Settings (Render fills most from `render.yaml` — check them):
   - Name: `tiffin-whatsapp-webhook`
   - Region: pick closest to you
   - Branch: `main`
   - Runtime: Python
   - Build Command: `pip install -r requirements.txt`
   - Start Command: `gunicorn app:app --bind 0.0.0.0:$PORT`
   - Instance Type: Free
5. Click **Create Web Service** and wait for deploy to go Live. Copy your URL, e.g. `https://tiffin-whatsapp-webhook.onrender.com`.
6. Test it: open `https://tiffin-whatsapp-webhook.onrender.com/health` — it should say `ok`.
   - Note: free Render services sleep after inactivity, so the first WhatsApp reply can take 30–60 seconds to wake up.
7. In Twilio Console, set the webhook to `https://tiffin-whatsapp-webhook.onrender.com/whatsapp` (POST), Save, then test from WhatsApp to +14155238886.

## Notes
- WhatsApp rule: free-form replies only work within 24 hours of the customer's last message. Outside that, use an approved template.
- Do not paste Account SID / Auth Token in chat. Signature validation (optional) can be added later with `TWILIO_AUTH_TOKEN` on the server.
