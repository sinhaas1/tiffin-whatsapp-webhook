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
    # Ashish's quick-reply text for 1: Mon-Fri menu, then Reply 5 / 3.
    # MENU is still sample data — swap for the real menu when he sends it.
    # Showing Mon-Fri only here, per his 1 text; Sat was in the sample.
    lines = ["Here's this week's menu (Mon–Fri):"]
    for day, lunch, dinner in MENU[:5]:
        lines.append(f"{day} — Lunch: {lunch}; Dinner: {dinner}")
    lines.append("Reply 5 to order or 3 to customize!")
    return "\n".join(lines)


def prices_text():
    # Ashish's quick-reply text for 2, with sample prices filled in
    # where we have them. Catering Sabji trays + minimum are real (CAD,
    # given 2026-11-28). Roti / Rice / Dessert tray prices are SAMPLE
    # numbers only, as Ashish asked — replace with real ones.
    return ("Regular Tiffin: $12 per tiffin / $55 per week\n"
            "Monthly Plan: $180 / month (Lunch Only), $320 / month (Lunch + Dinner)\n"
            "Catering — Minimum order value: 150 CAD\n"
            "Sabji Trays: Small 30 CAD, Medium 45 CAD, Large 55 CAD\n"
            "Roti Trays (sample): Small 20 CAD, Medium 30 CAD, Large 40 CAD\n"
            "Rice Trays (sample): Small 25 CAD, Medium 35 CAD, Large 45 CAD\n"
            "Dessert Trays (sample): Small 30 CAD, Medium 45 CAD, Large 60 CAD\n"
            "Delivery: Bowmanville 5 CAD, Courtice 15 CAD, Whitby 25 CAD")


def customization_text():
    return ("We're happy to adjust! Please tell us: spice level, allergies or foods "
            "to avoid (e.g., no onion/garlic), portion size, and any other requests. "
            "We'll confirm what we can accommodate.")


def hours_text():
    return ("We're open Monday to Friday, 9 AM to 5 PM. "
            "Orders must be placed before 12:30 PM everyday. "
            "Delivery: 5 PM - 8 PM. Saturdays are closed for regular orders. "
            "Catering requests need at least 5 days notice.")


def order_text():
    return ("Please reply with: 1) Regular tiffin or catering? 2) Start date or event date "
            "3) Number of tiffins/guests 4) Delivery address or pickup 5) Any dietary needs")


def callback_text():
    return ("Please send your name, phone number and preferred time for a call back, "
            "and we'll reach out soon!")


def book_text():
    return ("To confirm your booking, please send: your name, order type (tiffin/catering), "
            "dates, quantity and address. We'll reply with a confirmation and payment details. "
            "A booking is confirmed once payment is received.")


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
