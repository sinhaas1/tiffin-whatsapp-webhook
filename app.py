"""
Twilio WhatsApp webhook for Ashish's tiffin FAQ bot.
- Twilio POSTs form-encoded Body / From / To to /whatsapp
- We reply with TwiML <Response><Message>...</Message></Response>
- No Twilio REST API call is needed for auto-replies, so no
  Account SID / Auth Token needs to live in Muse.
- Menu / prices below are the SAMPLE data from demo-faq-bot.
  Swap them for the real menu/prices, or re-sync from the demo bot.
"""
from flask import Flask, request, Response
from xml.sax.saxutils import escape
import os

app = Flask(__name__)

MENU = [
    ("Monday", "Dal tadka, aloo gobi, 4 roti, jeera rice, salad",
     "Paneer butter masala, 4 roti, dal, rice"),
    ("Tuesday", "Rajma, bhindi fry, 4 roti, rice, salad",
     "Veg kadhai, dal fry, 4 roti, rice"),
    ("Wednesday", "Chole, palak sabzi, 4 roti, rice, salad",
     "Mix veg, dal, 4 roti, pulao"),
    ("Thursday", "Dal makhani, gobhi matar, 4 roti, rice, salad",
     "Baingan bharta, dal, 4 roti, rice"),
    ("Friday", "Kadhi pakoda, aloo beans, 4 roti, rice, salad",
     "Malai kofta, dal, 4 roti, rice — Gulab jamun with dinner"),
    ("Saturday", "Pav bhaji, pulao, salad",
     "Veg biryani, raita, dal"),
    ("Sunday", "Closed / No tiffin", "Closed / No tiffin"),
]

PRICING = [
    ("Single Tiffin (Trial)", "$12 / meal",
     "One lunch or dinner tiffin, roti, sabzi, dal, rice"),
    ("Weekly Plan", "$55 / week", "Lunch only, Mon–Sat"),
    ("Lunch Only — Monthly", "$180 / month", "Lunch Mon–Sat, 26 tiffins"),
    ("Lunch + Dinner — Monthly", "$320 / month",
     "Lunch + dinner Mon–Sat, best value"),
]

FALLBACK = ("Hi! I can help with this week's menu and tiffin prices. "
            "Try asking about those — or leave your question and the team will follow up.")


def weekly_menu_text():
    lines = ["Menu for this week (sample):"]
    for day, lunch, dinner in MENU:
        lines.append(f"{day} — Lunch: {lunch}; Dinner: {dinner}")
    return "\n".join(lines)


def prices_text():
    lines = ["Tiffin prices (sample):"]
    for name, price, desc in PRICING:
        lines.append(f"{name} — {price} ({desc})")
    return "\n".join(lines)


def answer_for(text):
    t = (text or "").lower().strip()
    # Single day
    for day, lunch, dinner in MENU:
        if day.lower() in t:
            return f"{day} — Lunch: {lunch}; Dinner: {dinner}"
    if any(k in t for k in ["menu", "today", "week", "lunch", "dinner", "food", "dish"]):
        return weekly_menu_text()
    if any(k in t for k in ["price", "pricing", "cost", "rate", "plan", "tiffin", "month", "week"]):
        return prices_text()
    if any(k in t for k in ["deliver", "delivery", "area", "location"]):
        return ("Yes — sample answer: we deliver in our local area. "
                "Delivery is included on monthly plans; a small fee applies to single tiffins.")
    if any(k in t for k in ["order", "book", "start", "subscribe", "payment", "pay"]):
        return ("Sample answer: message us here with your plan and start date, "
                "and we'll confirm your tiffin.")
    if t in ("hi", "hello", "hey", "hii"):
        return "Hi! Ask me about this week's menu or tiffin prices."
    return FALLBACK


def twiml(message):
    return Response(
        f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{escape(message)}</Message></Response>',
        mimetype="text/xml",
    )


@app.route("/whatsapp", methods=["POST"])
def whatsapp():
    body = request.form.get("Body", "")
    return twiml(answer_for(body))


@app.route("/reply_whatsapp", methods=["POST"])
def reply_whatsapp():
    body = request.form.get("Body", "")
    return twiml(answer_for(body))


@app.route("/health", methods=["GET"])
def health():
    return "ok", 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 3000))
    app.run(host="0.0.0.0", port=port)
