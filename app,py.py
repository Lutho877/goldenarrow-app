import os
app.secret_key = os.environ.get("SECRET_KEY", "dev_key") 
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify, send_from_directory
import sqlite3, os, qrcode, math
from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash

# SMS (Twilio)
from twilio.rest import Client

app = Flask(__name__)
app.secret_key = "super_secret_key"

DB = "goldenarrow.db"

# ------------------ TWILIO CONFIG ------------------
TWILIO_SID = "your_sid"
TWILIO_AUTH = "your_auth_token"
TWILIO_PHONE = "+1234567890"

client = Client(TWILIO_SID, TWILIO_AUTH)

def send_sms(to, message):
    try:
        client.messages.create(
            body=message,
            from_=TWILIO_PHONE,
            to=to
        )
    except Exception as e:
        print("SMS error:", e)

# ------------------ DB ------------------
def get_db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    cur = conn.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE,
        password TEXT,
        phone TEXT,
        balance REAL DEFAULT 0
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS tickets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        origin TEXT,
        destination TEXT,
        price REAL,
        qr_filename TEXT,
        valid_routes TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        message TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)

    conn.commit()
    conn.close()

init_db()

# ------------------ HELPERS ------------------
def add_notification(user_id, message):
    conn = get_db()
    conn.execute(
        "INSERT INTO notifications (user_id, message) VALUES (?,?)",
        (user_id, message)
    )
    conn.commit()
    conn.close()

# MOCK BUSES
BUSES = [
    {"id": "BUS100", "lat": -33.92, "lon": 18.42, "route": "R1"},
    {"id": "BUS200", "lat": -33.93, "lon": 18.43, "route": "R2"},
]

ROUTES = {
    "R1": ["Khayelitsha", "Nyanga", "Cape Town"],
    "R2": ["Mitchells Plain", "Philippi", "Cape Town"]
}

def distance(a,b,c,d):
    return math.sqrt((a-c)**2 + (b-d)**2)*111

def eta(d):
    return (d/40)*60

def find_buses(dest):
    return [b for b in BUSES if dest in ROUTES.get(b["route"],[])]

# ------------------ ROUTES ------------------

@app.route('/')
def index():
    return render_template("index.html")

@app.route('/register', methods=['GET','POST'])
def register():
    if request.method=='POST':
        u = request.form['username']
        p = generate_password_hash(request.form['password'])
        phone = request.form['phone']

        conn = get_db()
        try:
            conn.execute(
                "INSERT INTO users (username,password,phone) VALUES (?,?,?)",
                (u,p,phone)
            )
            conn.commit()
            flash("Registered!","success")
            return redirect(url_for('login'))
        except:
            flash("Username exists","danger")
        conn.close()
    return render_template("register.html")

@app.route('/login', methods=['GET','POST'])
def login():
    if request.method=='POST':
        u = request.form['username']
        p = request.form['password']

        conn = get_db()
        user = conn.execute("SELECT * FROM users WHERE username=?",(u,)).fetchone()
        conn.close()

        if user and check_password_hash(user['password'],p):
            session['user_id']=user['id']
            session['username']=user['username']
            return redirect(url_for('dashboard'))

        flash("Invalid login","danger")

    return render_template("login.html")

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    conn = get_db()
    bal = conn.execute(
        "SELECT balance FROM users WHERE id=?",
        (session['user_id'],)
    ).fetchone()['balance']
    conn.close()

    return render_template("dashboard.html", balance=bal)

@app.route('/reload', methods=['GET','POST'])
def reload():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    if request.method=='POST':
        amt=float(request.form['amount'])

        conn=get_db()
        conn.execute(
            "UPDATE users SET balance=balance+? WHERE id=?",
            (amt,session['user_id'])
        )

        user = conn.execute(
            "SELECT phone FROM users WHERE id=?",
            (session['user_id'],)
        ).fetchone()

        msg = f"Your account was reloaded with R{amt}."

        add_notification(session['user_id'], msg)
        send_sms(user['phone'], msg)

        conn.commit()
        conn.close()

        return redirect(url_for('dashboard'))

    return render_template("reload.html")

@app.route('/buy_ticket', methods=['GET','POST'])
def buy_ticket():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    if request.method=='POST':
        dest = request.form['destination']
        origin = request.form['origin']
        price = float(request.form['price'])

        conn = get_db()

        bal = conn.execute(
            "SELECT balance FROM users WHERE id=?",
            (session['user_id'],)
        ).fetchone()['balance']

        if bal < price:
            flash("Not enough balance","danger")
            return redirect(url_for('buy_ticket'))

        buses = find_buses(dest)
        routes = ",".join([b["route"] for b in buses])

        conn.execute(
            "UPDATE users SET balance=balance-? WHERE id=?",
            (price,session['user_id'])
        )

        os.makedirs("static/qrcodes", exist_ok=True)

        file = f"{datetime.now().timestamp()}.png"
        qrcode.make(dest).save("static/qrcodes/"+file)

        conn.execute("""
        INSERT INTO tickets (user_id,origin,destination,price,qr_filename,valid_routes)
        VALUES (?,?,?,?,?,?)
        """, (session['user_id'], origin, dest, price, file, routes))

        user = conn.execute(
            "SELECT phone FROM users WHERE id=?",
            (session['user_id'],)
        ).fetchone()

        # 🔥 UPDATED MESSAGE
        msg = f"Ticket purchased to {dest} from {origin}. Fare: R{price}."

        add_notification(session['user_id'], msg)
        send_sms(user['phone'], msg)

        conn.commit()
        conn.close()

        return redirect(url_for('my_tickets'))

    return render_template("buy_ticket.html")

@app.route('/tickets')
def my_tickets():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    conn = get_db()
    tickets = conn.execute(
        "SELECT * FROM tickets WHERE user_id=?",
        (session['user_id'],)
    ).fetchall()
    conn.close()

    return render_template("my_tickets.html", tickets=tickets)

@app.route('/notifications')
def notifications():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    conn = get_db()
    notes = conn.execute(
        "SELECT * FROM notifications WHERE user_id=? ORDER BY created_at DESC",
        (session['user_id'],)
    ).fetchall()
    conn.close()

    return render_template("notifications.html", notes=notes)

@app.route('/qrcode/<f>')
def qr(f):
    return send_from_directory("static/qrcodes", f)

@app.route('/track_bus')
def track_bus():
    return render_template("track_bus.html")

@app.route('/gtfs')
def gtfs():
    lat=float(request.args.get("lat",-33.92))
    lon=float(request.args.get("lon",18.42))

    data=[]
    for b in BUSES:
        d=distance(lat,lon,b["lat"],b["lon"])
        data.append({**b,"dist":round(d,2),"eta":round(eta(d))})

    return jsonify(data)

# ------------------ RUN ------------------
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=10000) 
