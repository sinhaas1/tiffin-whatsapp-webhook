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
- Call Back auto-log (2026-11-28): when a customer replies 6, the bot
  asks one question at a time — name, then phone, then preferred time —
  so each reply maps to exactly one sheet column and extra words can't
  break the mapping. The phone reply is scanned for a number; the name
  and time replies are taken as-is. The completed request is logged to
  the Google Sheet "Saumya Kitchen Call Back Log" with Status Pending
  via a Google Service Account. Set GOOGLE_SERVICE_ACCOUNT_JSON in
  Render env vars (the service account JSON) and share the sheet with
  that service account as Editor. If those env vars are not set, the bot
  still replies normally and just skips logging — it never crashes.
  "6 <details>" in one message is still supported as a shortcut.
"""
from flask import Flask, request, Response, send_from_directory, redirect
from xml.sax.saxutils import escape
from datetime import datetime
import json
import os
import re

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
    ("Saturday", "Closed for regular orders", "Closed for regular orders"),
    ("Sunday", "Closed / No tiffin", "Closed / No tiffin"),
]

PRICING = [
    ("Single Tiffin (Trial)", "$12 / meal",
     "One lunch or dinner tiffin, roti, sabzi, dal, rice"),
    ("Weekly Plan", "$55 / week", "Lunch only, Mon–Fri"),
    ("Lunch Only — Monthly", "$180 / month", "Lunch Mon–Fri"),
    ("Lunch + Dinner — Monthly", "$320 / month",
     "Lunch + dinner Mon–Fri, best value"),
]

FALLBACK = GREETING

# Negative scenario (Ashish, 2026-11-29, built locally 2026-11-29):
# an out-of-range number such as 8, or any unrecognised free text, gets
# the welcome menu again plus one line saying it wasn't recognised.
# Greetings (hi/hello/empty) still get the plain GREETING, not this line.
UNRECOGNISED = ("I didn't recognise that — please reply with a number "
                 "from 1 to 7.\n\n" + GREETING)

# --- Google Sheets call-back logging -------------------------------------
# Sheet created 2026-11-28: "Saumya Kitchen Call Back Log"
# https://docs.google.com/spreadsheets/d/1MFOkBHC_aeUP2IqFMIH_YrTzLvk-sritRRx9GPusTvg/edit
# Headers (Sheet1!A1:H1): Date Received, Customer Name, Phone,
# Preferred Call Time, What They Asked About, Status, Called Back On, Notes
GOOGLE_SHEET_ID = os.environ.get(
    "GOOGLE_SHEET_ID", "1MFOkBHC_aeUP2IqFMIH_YrTzLvk-sritRRx9GPusTvg")
_sheets_client = None
_sheets_tried = False

# In-memory pending call-back state: From number -> {"stage": "name"/"phone"/"time",
# "name": str, "phone": str}. Step-by-step so each reply maps to exactly
# one sheet column — no free-text comma parsing. Works while the Render
# instance stays awake; if it sleeps/restarts, the customer just sends 6
# again. Never blocks a reply.
PENDING_CALLBACK = {}


def clean_name(raw):
    """Strip 'my name is', 'I am', 'Hi' etc. so 'Hi my name is John Smith'
    becomes 'John Smith'."""
    s = (raw or "").strip()
    low = s.lower()
    for prefix in ("hi my name is", "hello my name is", "hey my name is",
                   "my name is", "hi i'm", "hello i'm", "i'm", "hi i am",
                   "hello i am", "i am", "this is", "name is"):
        if low.startswith(prefix):
            s = s[len(prefix):].strip()
            low = s.lower()
            break
    s = re.sub(r"^(hi|hello|hey)[, ]+", "", s, flags=re.I)
    return s.strip(" .")


def extract_phone(raw, fallback=""):
    """Pull a phone number out of free text, e.g. 'My number is 416-555-1234'
    -> '416-555-1234'. Falls back to the WhatsApp number Twilio gives us."""
    m = re.search(r"\+?1?[\s\-.]?\(?\d{3}\)?[\s\-.]\d{3}[\s\-.]\d{4}", raw or "")
    if m:
        return m.group(0).strip()
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) >= 10:
        return digits[-10:]
    return fallback


def _get_sheets_client():
    global _sheets_client, _sheets_tried
    if _sheets_client is not None:
        return _sheets_client
    if _sheets_tried:
        return None
    _sheets_tried = True
    try:
        import gspread
        from google.oauth2.service_account import Credentials
        info_json = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
        info_file = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE", "").strip()
        scopes = ["https://www.googleapis.com/auth/spreadsheets"]
        if not info_json and not (info_file and os.path.exists(info_file)):
            print("[sheets] GOOGLE_SERVICE_ACCOUNT_JSON not set in this process, "
                  "skipping Sheets logging", flush=True)
            return None
        if info_json:
            info = json.loads(info_json)
            creds = Credentials.from_service_account_info(info, scopes=scopes)
        elif info_file and os.path.exists(info_file):
            creds = Credentials.from_service_account_file(info_file, scopes=scopes)
        else:
            return None
        _sheets_client = gspread.authorize(creds)
        return _sheets_client
    except Exception as e:
        print(f"[sheets] could not init Google Sheets client: {e}", flush=True)
        return None


def log_callback_to_sheet(name, phone, preferred_time, details, from_number):
    """Append one call-back row. Returns True if logged, False otherwise.
    Never raises — a logging failure must never stop the WhatsApp reply."""
    try:
        client = _get_sheets_client()
        if client is None:
            print("[sheets] no Sheets client, could not log call-back", flush=True)
            return False
        sheet = client.open_by_key(GOOGLE_SHEET_ID).sheet1
        now = datetime.now().strftime("%Y-%m-%d %H:%M")
        row = [now, name or "", phone or from_number or "",
               preferred_time or "", details or "", "Pending", "", ""]
        sheet.append_row(row, value_input_option="USER_ENTERED")
        return True
    except Exception as e:
        print(f"[sheets] could not log call-back: {e}", flush=True)
        return False


# Startup diagnostic (no secrets printed): shows in Render Logs at
# "Running 'python3 app.py'" so we can see if the env vars reached the process.
print(f"[sheets] startup: GOOGLE_SHEET_ID set={bool(GOOGLE_SHEET_ID)}, "
      f"GOOGLE_SERVICE_ACCOUNT_JSON set={bool(os.environ.get('GOOGLE_SERVICE_ACCOUNT_JSON', '').strip())}",
      flush=True)


def parse_labelled_details(raw, from_number):
    """Parse a labelled reply, e.g. Adam's test:
    Name : adam
    Phone number : 6472847000
    Preferred time to call back : 1 PM - 2PM
    Returns (name, phone, preferred) or None if no labels found."""
    if not raw or ":" not in raw:
        return None
    name = phone = preferred = ""
    for line in (raw or "").splitlines():
        if ":" not in line:
            continue
        label, value = line.split(":", 1)
        label = label.strip().lower()
        value = value.strip()
        if not value:
            continue
        if label in ("name", "customer name", "your name"):
            name = value
        elif "phone" in label or "number" in label or "mobile" in label:
            phone = extract_phone(value, "")
        elif "preferred" in label or "call back" in label or "time" in label:
            preferred = value
    if name or phone:
        return name, phone or from_number or "", preferred
    return None


def parse_callback_details(raw, from_number):
    """Split 'Name, phone, time' (commas or new lines) into fields.
    Phone defaults to the WhatsApp number Twilio gives us."""
    parts = [p.strip() for p in re.split(r"[,\n]", raw or "") if p.strip()]
    # Drop a leading "6" if present, e.g. "6 John, 416..., tomorrow 10am"
    if parts and parts[0].strip("️⃣. ):-") == "6":
        parts = parts[1:]
    name = parts[0] if len(parts) > 0 else ""
    phone = from_number or ""
    preferred = ""
    if len(parts) > 2:
        preferred = parts[2]
        # if part 2 looks like a phone number, treat it as phone instead
        if re.search(r"\d{3,}", parts[1]):
            phone = parts[1]
    elif len(parts) == 2:
        # second part is either a phone number or a preferred time
        if re.search(r"\d{3,}", parts[1]):
            phone = parts[1]
        else:
            preferred = parts[1]
    return name, phone, preferred, raw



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
    if ORDER_FORM_URL:
        return ("To place your order, please fill in this form:\n"
                f"{ORDER_FORM_URL}\n"
                "It takes a minute — your name, phone, order type, dates, "
                "delivery details, spice level and any dietary needs. "
                "We'll confirm your order once we've seen it.")
    return ("Please reply with: 1) Regular tiffin or catering? 2) Start date or event date "
            "3) Number of tiffins/guests 4) Delivery address or pickup 5) Any dietary needs")


def callback_text():
    return ("Please send your details in one message, like this:\n"
            "Name: Alex\n"
            "Phone number: 4683430809\n"
            "Preferred time: tomorrow 10am\n"
            "Or just reply with your name first and I'll ask you the rest one by one.")


def book_text():
    if ORDER_FORM_URL:
        return ("To reserve your tiffin or catering date, please fill in this form:\n"
                f"{ORDER_FORM_URL}\n"
                "We'll reply with a confirmation and payment details. "
                "A booking is confirmed once payment is received.")
    return ("To confirm your booking, please send: your name, order type (tiffin/catering), "
            "dates, quantity and address. We'll reply with a confirmation and payment details. "
            "A booking is confirmed once payment is received.")


def handle_message(text, from_number):
    """Route one WhatsApp message, handling the 6 call-back flow first.
    Step-by-step: 6 -> ask name -> ask phone -> ask time -> log.
    Each reply maps to exactly one sheet column, so extra words can't
    break the mapping. A phone number is pulled out of the phone reply
    with a regex; the name and time replies are taken as-is.
    Returns the reply text."""
    raw = (text or "").strip()
    t = raw.lower()
    sender = from_number or ""
    # Labelled reply in one message — "Name: adam / Phone number: 647... /
    # Preferred time to call back: 1 PM - 2PM" — log it straight away,
    # whether or not we're mid step-by-step flow. This is the format
    # Adam used in the 2026-11-28 live test.
    labelled = parse_labelled_details(raw, sender)
    if labelled:
        PENDING_CALLBACK.pop(sender, None)
        name, phone, preferred = labelled
        logged = log_callback_to_sheet(name, phone, preferred,
                                       "Call back request", sender)
        if logged:
            return ("Thank you! We've logged your call back request and will "
                    f"call you back {preferred or 'at your preferred time'}.")
        return ("Thank you! We've noted your call back request. "
                f"We'll call you back {preferred or 'at your preferred time'}.")
    # Phone-only recovery (Alex bug, 2026-11-29 00:19 EST): if Render
    # restarts/sleeps, the in-memory pending flow is wiped, and a phone
    # number on its own used to fall through to the greeting. Now, a
    # 10-digit number with no pending flow starts a recovered flow:
    # save the phone, ask for the name, then the time.
    digits_only = re.sub(r"\D", "", raw)
    if sender not in PENDING_CALLBACK and len(digits_only) >= 10 and len(raw) <= 20:
        PENDING_CALLBACK[sender] = {"stage": "name", "name": "",
                                    "phone": digits_only[-10:]}
        return "Thanks! What's your name?"
    # Customer sends a menu number / greeting mid-flow — cancel the flow.
    # Only a message that IS just a menu number cancels it — a phone
    # number starting with 4, 5, etc. must NOT cancel it (Alex bug:
    # 4683430809 starts with 4 and used to cancel the flow).
    if sender in PENDING_CALLBACK:
        if t.strip() in ("1", "2", "3", "4", "5", "7", "hi", "hello", "hey", "menu"):
            PENDING_CALLBACK.pop(sender, None)
            return answer_for(text)
        # Mid-flow out-of-range number (e.g. 8): cancel the flow and
        # return the negative-scenario reply instead of treating "8"
        # as a name, phone number or time. Only short numbers count:
        # a 10-digit phone number at the phone stage must NOT cancel
        # the flow (Alex bug: 4683430809).
        _stripped_num = t.strip("️⃣. ):-")
        if re.fullmatch(r"[0-9]+", _stripped_num) and len(_stripped_num) <= 2:
            PENDING_CALLBACK.pop(sender, None)
            return answer_for(text)
        state = PENDING_CALLBACK[sender]
        if state["stage"] == "name":
            state["name"] = clean_name(raw)
            first = clean_name(raw).split()[0] if clean_name(raw).split() else ""
            # Recovery case: phone was already saved before the restart,
            # so skip asking for it again and go straight to the time.
            if state.get("phone"):
                state["stage"] = "time"
                return "And what's the best time to call you? For example, tomorrow 10am."
            state["stage"] = "phone"
            return (f"Thanks {first}! What's the best phone number to reach "
                    "you on? Just reply with the number.")
        if state["stage"] == "phone":
            state["phone"] = extract_phone(raw, sender)
            state["stage"] = "time"
            return "And what's the best time to call you? For example, tomorrow 10am."
        if state["stage"] == "time":
            PENDING_CALLBACK.pop(sender, None)
            preferred = raw
            logged = log_callback_to_sheet(
                state.get("name", ""), state.get("phone", sender) or sender,
                preferred, "Call back request", sender)
            if logged:
                return ("Thank you! We've logged your call back request and will "
                        f"call you back {preferred}.")
            return ("Thank you! We've noted your call back request. "
                    f"We'll call you back {preferred}.")
    # Start of the flow: "6" alone, or "6" + details in one message
    if t[:1] == "6":
        rest = t[1:].strip("️⃣. ):-")
        if len(rest) > 3:
            # Shortcut: "6 John, 416-555-1234, tomorrow 10am" — still supported
            name, phone, preferred, _details = parse_callback_details(raw, sender)
            logged = log_callback_to_sheet(name, phone, preferred,
                                           "Call back request", sender)
            if logged:
                return ("Thank you! We've logged your call back request and will "
                        "call you back at your preferred time.")
            return ("Thank you! We've noted your call back request. "
                    "We'll call you back at your preferred time.")
        PENDING_CALLBACK[sender] = {"stage": "name", "name": "", "phone": ""}
        return callback_text()
    return answer_for(text)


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
    # Customizations BEFORE menu: "menu customizations" contains the word
    # "menu" but is asking about spice / dietary / swaps, not the menu.
    if any(k in t for k in ["custom", "spice", "spicy", "dietary", "jain", "allergy", "swap"]):
        return customization_text()
    if any(k in t for k in ["menu", "today", "week", "lunch", "dinner", "food", "dish"]):
        return weekly_menu_text()
    if any(k in t for k in ["price", "pricing", "cost", "rate", "plan", "tiffin", "month"]):
        return prices_text()
    # Call back BEFORE hours: "preferred time to call back" contains the
    # word "time", which used to wrongly return the hours reply (Adam test,
    # 2026-11-28 — bot replied with hours instead of logging the call back).
    if any(k in t for k in ["call back", "callback", "call me", "phone call", "preferred time"]):
        return callback_text()
    if any(k in t for k in ["hours", "open", "timing", "time", "when are you", "delivery time"]):
        return hours_text()
    if any(k in t for k in ["book", "reserve", "booking"]):
        return book_text()
    if any(k in t for k in ["deliver", "delivery", "area", "location"]):
        return ("Delivery: Bowmanville 5 CAD, Courtice 15 CAD, Whitby 25 CAD. "
                "Delivery window: 5 PM - 8 PM.")
    if any(k in t for k in ["order", "start", "subscribe", "payment", "pay"]):
        return order_text()
    # Safety net (Alex bug): a bare phone number must never return the
    # greeting — it's almost certainly a call-back reply whose flow was lost.
    if len(re.sub(r"\D", "", raw)) >= 10:
        return callback_text()
    # Anything reaching here is unrecognised (greetings and keywords were
    # handled above, and an empty message returns GREETING earlier):
    # a bare out-of-range number such as 8, or free text with no keyword.
    return UNRECOGNISED


def twiml(message):
    return Response(
        f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{escape(message)}</Message></Response>',
        mimetype="text/xml",
    )


# --- Weekly menu image (MVP2, 2026-11-29) ----------------------------------
# When a customer asks for the week's menu, the bot sends menu.png as a
# WhatsApp image (TwiML <Media>) instead of the text menu. menu.png lives
# in the repo root next to app.py and is served at /menu.png; regenerate it
# with make_menu_image.py after editing MENU above. To host the image
# elsewhere, set MENU_IMAGE_URL to its full https URL — the bot will use
# that instead of its own /menu.png.
MENU_IMAGE_FILE = "menu.png"
MENU_IMAGE_URL = os.environ.get("MENU_IMAGE_URL", "").strip()
MENU_CAPTION = ("Here's this week's menu from Saumya's Kitchen! "
                "Reply 5 to order or 3 to customize.")


def menu_image_url():
    if MENU_IMAGE_URL:
        return MENU_IMAGE_URL
    # request.host_url is the public Render URL in production
    # (https://tiffin-whatsapp-webhook-1.onrender.com/) and the local
    # address when testing — Twilio fetches the image from this URL.
    return request.host_url.rstrip("/") + "/" + MENU_IMAGE_FILE


def is_menu_request(text, from_number):
    """True when the message asks for the week's menu (option 1 or a menu
    keyword). Never true mid call-back flow, or for a time/phone reply."""
    if from_number in PENDING_CALLBACK:
        return False
    raw = (text or "").strip()
    t = raw.lower()
    if not t:
        return False
    # A time reply ("today 4.30 pm", "tomorrow 10am") or a phone number
    # must never be treated as a menu request.
    if re.search(r"\b\d{1,2}(:|\.)\d{2}\s*[ap]m\b", t) or "am" in t.split() or "pm" in t.split():
        return False
    if len(re.sub(r"\D", "", raw)) >= 10:
        return False
    # Other options win over the word "menu" (e.g. "menu customizations").
    if any(k in t for k in ["custom", "spice", "price", "pricing", "cost",
                            "hour", "open", "order", "book", "call back",
                            "callback", "call me"]):
        return False
    if t[:1] == "1":
        rest = t[1:].strip("️⃣. ):-")
        if rest == "" or rest.startswith("menu"):
            return True
    if t in ("menu", "weekly menu", "week menu", "this week's menu",
             "show menu", "menu please", "see menu", "this week"):
        return True
    return any(k in t for k in ["menu", "week", "lunch", "dinner", "food", "dish"])


def twiml_media(message, media_url):
    return Response(
        '<?xml version="1.0" encoding="UTF-8"?>'
        f"<Response><Message><Body>{escape(message)}</Body>"
        f"<Media>{escape(media_url)}</Media></Message></Response>",
        mimetype="text/xml",
    )


# --- Owner orders page (MVP2 for option 5, 2026-11-29) ----------------------
# The Orders Log lives in Google Sheets now (moved from Excel):
# "Saumya's Kitchen Orders Log"
# https://docs.google.com/spreadsheets/d/1lVJyX7QjjRMB8_S3go0Zp1zIxA2LkVCrlYqLidxzQfU/edit
# The order form (Google Form, once created) feeds its responses into that
# sheet. This page lists the orders grouped by date, and the owner changes
# an order's Status here — the change is written back to the sheet.
# Set ORDER_SHEET_ID and ORDER_FORM_URL in Render env vars, and share the
# sheet with the service account (saumya-kitchen-bot@saumya-kitchen.
# iam.gserviceaccount.com) as Editor, as for the Call Back Log.
ORDER_SHEET_ID = os.environ.get(
    "ORDER_SHEET_ID", "1lVJyX7QjjRMB8_S3go0Zp1zIxA2LkVCrlYqLidxzQfU")
ORDER_FORM_URL = os.environ.get(
    "ORDER_FORM_URL",
    "https://docs.google.com/forms/d/e/1FAIpQLSehfLNq6oQ0TZe0sOf7roCoR0EtxBbw9IstuS5YWi87H_XMsQ/viewform").strip()
ORDER_STATUSES = ["New", "Confirmed", "Completed", "Cancelled"]
# Column N (1-based) in the Orders Log sheet is Order Status.
ORDER_STATUS_COL = 14
_orders_sheet = None


def _get_orders_sheet():
    global _orders_sheet
    if _orders_sheet is not None:
        return _orders_sheet
    client = _get_sheets_client()
    if client is None:
        return None
    try:
        _orders_sheet = client.open_by_key(ORDER_SHEET_ID).sheet1
        return _orders_sheet
    except Exception as e:
        print(f"[orders] could not open Orders Log sheet: {e}", flush=True)
        return None


def get_orders():
    """Return (headers, rows) where each row is (sheet_row_number, [cells]).
    Skips fully empty rows. Never raises."""
    sheet = _get_orders_sheet()
    if sheet is None:
        return None, []
    try:
        values = sheet.get_all_values()
    except Exception as e:
        print(f"[orders] could not read Orders Log sheet: {e}", flush=True)
        return None, []
    if not values:
        return [], []
    headers = values[0]
    rows = []
    for i, row in enumerate(values[1:], start=2):
        if any((c or "").strip() for c in row):
            rows.append((i, row))
    return headers, rows


def render_orders_html(headers, rows, message=""):
    """Pure HTML for the owner orders page. Rows are grouped by Order Date
    (column A), newest first; each order has a Status dropdown that posts
    back to /orders/status and updates the sheet."""
    def esc(v):
        return escape(v or "")

    groups = {}
    order = []
    for num, row in rows:
        raw_date = (row[0] if len(row) > 0 else "").strip() or "No date"
        # Group by the calendar date. The Orders Log tab uses ISO
        # timestamps ("2026-11-29 10:00"); a linked Google Form stamps
        # "11/29/2026 17:52:00" instead — parse both.
        date = raw_date
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d", "%m/%d/%Y %H:%M:%S",
                    "%m/%d/%Y %H:%M"):
            try:
                date = datetime.strptime(raw_date, fmt).strftime("%Y-%m-%d")
                break
            except ValueError:
                continue
        if date not in groups:
            groups[date] = []
            order.append(date)
        groups[date].append((num, row))
    # Newest date first (ISO dates sort lexicographically).
    order.sort(reverse=True)

    show = ["Customer Name", "Phone", "Order Type", "Plan / Items",
            "End Date", "Quantity", "Start Date / Event Date",
            "Delivery Area", "Delivery Address", "Spice Level",
            "Dietary Needs", "Swaps / Customizations"]
    # Header lookup is case-insensitive: the linked form's response tab
    # writes its own headers ("Order type", "Plan / Items (catering
    # only)"), which differ in case and suffixes from the canonical ones.
    def _norm(s):
        return re.sub(r"\s+", " ", (s or "").strip().lower())
    idx = {}
    for i, name in enumerate(headers):
        n = _norm(name)
        if n not in idx:
            idx[n] = i
    for want in show + ["Order Status", "Unit Price (CAD)",
                        "Total Price (CAD)", "Amount Paid (CAD)",
                        "Payment Status", "Notes"]:
        n = _norm(want)
        if n not in idx:
            # Fall back to a prefix match, e.g. "plan / items
            # (catering only)" for "plan / items".
            for key, i in idx.items():
                if key.startswith(n) or n.startswith(key):
                    idx[n] = i
                    break

    parts = ["<!DOCTYPE html><html><head><meta charset='utf-8'>"
             "<meta name='viewport' content='width=device-width, initial-scale=1'>"
             "<title>Saumya's Kitchen — Orders</title><style>"
             "body{font-family:Arial,sans-serif;margin:24px;color:#333;background:#fffbf0}"
             "h1{color:#9e3e00}h2{color:#9e3e00;margin-top:28px}"
             "table{border-collapse:collapse;width:100%;margin-bottom:8px}"
             "th,td{border:1px solid #e8d6be;padding:8px;text-align:left;vertical-align:top}"
             "th{background:#f7e8d0}select{padding:6px;font-size:15px}"
             ".msg{background:#e6f4ea;padding:10px;margin-bottom:16px}"
             ".empty{color:#666}</style></head><body>"
             "<h1>Saumya's Kitchen — Orders</h1>"]
    if message:
        parts.append(f"<div class='msg'>{esc(message)}</div>")
    if not rows:
        parts.append("<p class='empty'>No orders yet. Orders from the order "
                     "form will appear here.</p>")
    for date in order:
        parts.append(f"<h2>{esc(date)}</h2><table><tr>")
        parts.append("<th>Status</th>")
        for col in show:
            parts.append(f"<th>{esc(col)}</th>")
        parts.append("<th>Unit Price</th><th>Total</th><th>Paid</th>"
                     "<th>Payment Status</th><th>Notes</th></tr>")
        for num, row in groups[date]:
            def cell(name):
                i = idx.get(_norm(name))
                return esc(row[i]) if i is not None and i < len(row) else ""
            status = cell("Order Status") or "New"
            parts.append("<tr><td><form method='post' action='/orders/status'>"
                         f"<input type='hidden' name='row' value='{num}'>"
                         "<select name='status' onchange='this.form.submit()'>")
            for s in ORDER_STATUSES:
                sel = " selected" if s == status else ""
                parts.append(f"<option value='{s}'{sel}>{s}</option>")
            parts.append("</select></form></td>")
            for col in show:
                parts.append(f"<td>{cell(col)}</td>")
            parts.append(f"<td>{cell('Unit Price (CAD)')}</td>"
                         f"<td>{cell('Total Price (CAD)')}</td>"
                         f"<td>{cell('Amount Paid (CAD)')}</td>"
                         f"<td>{cell('Payment Status')}</td>"
                         f"<td>{cell('Notes')}</td></tr>")
        parts.append("</table>")
    parts.append("</body></html>")
    return "".join(parts)


@app.route("/orders", methods=["GET"])
def orders_page():
    headers, rows = get_orders()
    if headers is None:
        return Response(
            "<h1>Saumya's Kitchen — Orders</h1>"
            "<p>The Orders Log sheet could not be opened. Check that "
            "GOOGLE_SERVICE_ACCOUNT_JSON and ORDER_SHEET_ID are set on "
            "Render, and that the sheet is shared with the service account "
            "as Editor.</p>",
            mimetype="text/html", status=503)
    msg = request.args.get("msg", "")
    return Response(render_orders_html(headers, rows, msg),
                    mimetype="text/html")


@app.route("/orders/status", methods=["POST"])
def orders_status():
    try:
        row = int(request.form.get("row", "0"))
    except ValueError:
        row = 0
    status = (request.form.get("status", "") or "").strip()
    if row < 2 or status not in ORDER_STATUSES:
        return redirect("/orders?msg=" + "Invalid+status+update.", code=303)
    sheet = _get_orders_sheet()
    if sheet is None:
        return redirect("/orders?msg=" + "Sheet+not+available.", code=303)
    try:
        sheet.update_cell(row, ORDER_STATUS_COL, status)
        print(f"[orders] row {row} status -> {status}", flush=True)
        return redirect("/orders?msg=" + f"Order+row+{row}+set+to+{status}.",
                        code=303)
    except Exception as e:
        print(f"[orders] could not update status: {e}", flush=True)
        return redirect("/orders?msg=" + "Could+not+update+the+sheet.",
                        code=303)


@app.route("/menu.png", methods=["GET"])
def menu_image():
    return send_from_directory(os.path.dirname(os.path.abspath(__file__)),
                               MENU_IMAGE_FILE, mimetype="image/png")


@app.route("/whatsapp", methods=["POST"])
def whatsapp():
    body = request.form.get("Body", "")
    sender = request.form.get("From", "")
    if is_menu_request(body, sender):
        return twiml_media(MENU_CAPTION, menu_image_url())
    return twiml(handle_message(body, sender))


@app.route("/reply_whatsapp", methods=["POST"])
def reply_whatsapp():
    body = request.form.get("Body", "")
    sender = request.form.get("From", "")
    if is_menu_request(body, sender):
        return twiml_media(MENU_CAPTION, menu_image_url())
    return twiml(handle_message(body, sender))


@app.route("/health", methods=["GET"])
def health():
    return "ok", 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 3000))
    app.run(host="0.0.0.0", port=port)
