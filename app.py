"""
Twilio WhatsApp webhook for Saumya's Kitchen (Ashish's tiffin business).
- Twilio POSTs form-encoded Body / From / To to /whatsapp
- We reply with TwiML <Response><Message>...</Message></Response>
- No Twilio REST API call is needed for auto-replies, so no
  Account SID / Auth Token needs to live in Muse.
- Menu / prices below are the SAMPLE data from demo-faq-bot.
  Swap them for the real menu/prices, or re-sync from the demo bot.
- Greeting + numbered menu (1-7) added 2026-11-28 per Ashish:
  any greeting / unrecognised message gets the Saumya's Kitchen
  welcome message; 1-7 reply with that section.
"""
from flask import Flask, request, Response
from xml.sax.saxutils import escape
import os

app = Flask(__name__)

GREETING = """🍛 Welcome to Saumya's Kitchen! 🍛

Thank you for reaching out! We serve fresh, homestyle Indian vegetarian tiffins, made with love.

Please reply with a number so we can help you faster:

1️⃣ Weekly Menu: see this week's lunch menu
2️⃣ Pricing: tiffin plans and catering rates
3️⃣ Menu Customizations: spice level, dietary needs, swaps
4️⃣ Hours of Operation: when we're open and delivery times
5️⃣ Place an Order: regular tiffin or catering
6️⃣ Request a Call Back: send your name, number and best time to call
7️⃣ Book Your Order: reserve your tiffin or catering date

We'll get back to you as soon as we can. Thank you for choosing Saumya's Kitchen! 🙏"""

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

FALLBACK = GREETING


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


def customization_text():
    return ("Menu Customizations — Saumya's Kitchen:\n"
            "Tell us your spice level (mild / medium / spicy), any dietary needs "
            "(e.g. no onion-garlic, Jain, gluten-free, allergies), and any swaps "
            "you'd like. Just reply here with the details and we'll confirm what we can do.")


def hours_text():
    return ("Hours of Operation — Saumya's Kitchen:\n"
            "We're open Mon–Sat for lunch and dinner tiffins, and closed on Sundays / No tiffin. "
            "Delivery times are confirmed when you order — reply 5 to place an order, "
            "or 6 to request a call back.")


def order_text():
    return ("Place an Order — Saumya's Kitchen:\n"
            "Reply here with: 1) your plan (Single / Weekly / Monthly Lunch Only / "
            "Monthly Lunch + Dinner), 2) your start date, 3) lunch, dinner or both. "
            "We'll confirm your tiffin.")


def callback_text():
    return ("Request a Call Back — Saumya's Kitchen:\n"
            "Reply here with your name, your phone number, and the best time to call you. "
            "We'll call you back as soon as we can.")


def book_text():
    return ("Book Your Order — Saumya's Kitchen:\n"
            "Reply here with: 1) tiffin or catering, 2) the date you want it for, "
            "3) your plan and how many people / tiffins. "
            "We'll confirm your booking and hold your date.")


def answer_for(text):
    raw = (text or "").strip()
    t = raw.lower()
    # Numbered menu 1-7 — exact number, or number + words, e.g. "1" or "1 menu"
    num = None
    if t[:1] in ("1", "2", "3", "4", "5", "6", "7"):
        # accept "1", "1️⃣", "1.", "1 - menu", "1 menu"
        rest = t[1:].strip("️⃣. ):-")
        if rest == "" or rest.startswith(("menu", "price", "pricing", "custom", "hour", "order", "call", "book")):
            num = t[:1]
    if num == "1":
        return weekly_menu_text()
    if num == "2":
        return prices_text()
    if num == "3":
        return customization_text()
    if num == "4":
        return hours_text()
    if num == "5":
        return order_text()
    if num == "6":
        return callback_text()
    if num == "7":
        return book_text()
    # Greetings / first message / unrecognised -> welcome greeting
    if t in ("", "hi", "hello", "hey", "hii", "namaste", "start", "menu"):
        # "menu" alone is option 1 in spirit, but keep greeting for hi/hello;
        # fall through for "menu" below
        if t != "menu":
            return GREETING
    # Keyword replies
    for day, lunch, dinner in MENU:
        if day.lower() in t:
            return f"{day} — Lunch: {lunch}; Dinner: {dinner}"
    if any(k in t for k in ["menu", "today", "week", "lunch", "dinner", "food", "dish"]):
        return weekly_menu_text()
    if any(k in t for k in ["price", "pricing", "cost", "rate", "plan", "tiffin", "month"]):
        return prices_text()
    if any(k in t for k in ["custom", "spice", "spicy", "dietary", "jain", "allergy", "swap"]):
        return customization_text()
    if any(k in t for k in ["hours", "open", "timing", "time", "when are you", "delivery time"]):
        return hours_text()
    if any(k in t for k in ["call back", "callback", "call me", "phone call"]):
        return callback_text()
    if any(k in t for k in ["book", "reserve", "booking"]):
        return book_text()
    if any(k in t for k in ["deliver", "delivery", "area", "location"]):
        return ("Yes — sample answer: we deliver in our local area. "
                "Delivery is included on monthly plans; a small fee applies to single tiffins.")
    if any(k in t for k in ["order", "start", "subscribe", "payment", "pay"]):
        return order_text()
    return GREETING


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
