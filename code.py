import argparse
import sqlite3
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

DB_PATH = Path.home() / ".fittrack_ai.db"
MET_VALUES = {
    "walking": 3.5,
    "running": 9.8,
    "cycling": 7.5,
    "swimming": 6.0,
    "yoga": 2.5,
    "hiit": 8.0,
    "strength": 5.0,
    "squat": 5.0,
    "pushup": 3.8,
    "curl": 3.5,
}

ACTIVITY_FACTORS = {
    "sedentary": 1.2,
    "light": 1.375,
    "moderate": 1.55,
    "active": 1.725,
    "athlete": 1.9,
}


REP_CONFIG = {
    "squat":  {"start": 160, "peak": 95,  "joints": ("hip", "knee", "ankle")},
    "pushup": {"start": 155, "peak": 90,  "joints": ("shoulder", "elbow", "wrist")},
    "curl":   {"start": 150, "peak": 50,  "joints": ("shoulder", "elbow", "wrist")},
    
}
SECONDS_PER_REP = {"squat": 3.0, "pushup": 3.0, "curl": 3.0, "Arm Circles": 3.0}

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS profile (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            name TEXT, age INTEGER, sex TEXT,
            height_cm REAL, weight_kg REAL, goal_weight_kg REAL, activity TEXT
        );
        CREATE TABLE IF NOT EXISTS workouts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            day TEXT, exercise TEXT, minutes REAL, reps INTEGER, calories REAL,
            source TEXT
        );
        CREATE TABLE IF NOT EXISTS weights (
            day TEXT PRIMARY KEY, weight_kg REAL
        );
        """
    )
    return conn


def get_profile(conn):
    row = conn.execute("SELECT * FROM profile WHERE id = 1").fetchone()
    if row is None:
        sys.exit("No profile found. Create one first:\n"
                 "  python fittrack_ai.py profile --name YOU --age 25 --sex male "
                 "--height 175 --weight 75 --goal-weight 70 --activity moderate")
    return row


def latest_weight(conn, profile):
    row = conn.execute("SELECT weight_kg FROM weights ORDER BY day DESC LIMIT 1").fetchone()
    return row["weight_kg"] if row else profile["weight_kg"]

def bmi(weight_kg, height_cm):
    return weight_kg / ((height_cm / 100) ** 2)


def bmi_category(value):
    if value < 18.5:
        return "Underweight"
    if value < 25:
        return "Normal"
    if value < 30:
        return "Overweight"
    return "Obese"


def bmr(weight_kg, height_cm, age, sex):
    """Mifflin-St Jeor equation."""
    base = 10 * weight_kg + 6.25 * height_cm - 5 * age
    return base + 5 if sex == "male" else base - 161


def tdee(bmr_value, activity):
    return bmr_value * ACTIVITY_FACTORS[activity]


def calories_burned(exercise, weight_kg, minutes):
    met = MET_VALUES.get(exercise, 4.0)
    return met * weight_kg * (minutes / 60.0)

def linear_fit(xs, ys):
    """Least-squares line y = m*x + c (uses numpy if present, else pure Python)."""
    try:
        import numpy as np
        m, c = np.polyfit(xs, ys, 1)
        return float(m), float(c)
    except ImportError:
        n = len(xs)
        mx, my = sum(xs) / n, sum(ys) / n
        denom = sum((x - mx) ** 2 for x in xs)
        m = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / denom
        return m, my - m * mx


def forecast_goal(conn, profile):
    rows = conn.execute("SELECT day, weight_kg FROM weights ORDER BY day").fetchall()
    if len(rows) < 3:
        return None, "Log at least 3 weight entries (python fittrack_ai.py weight 74.5) to enable forecasting."

    d0 = datetime.strptime(rows[0]["day"], "%Y-%m-%d").date()
    xs = [(datetime.strptime(r["day"], "%Y-%m-%d").date() - d0).days for r in rows]
    ys = [r["weight_kg"] for r in rows]
    if len(set(xs)) < 2:
        return None, "Need weight entries on different days."

    slope, intercept = linear_fit(xs, ys)  # kg per day
    goal = profile["goal_weight_kg"]
    current = ys[-1]

    if abs(current - goal) < 0.2:
        return None, "You've reached your goal weight. Great job!"
    if (goal < current and slope >= 0) or (goal > current and slope <= 0):
        return None, (f"Your trend is {slope * 7:+.2f} kg/week, which is moving away from "
                      f"your goal of {goal} kg. Time to adjust diet/training.")

    days_needed = (goal - intercept) / slope - xs[-1]
    eta = date.today() + timedelta(days=int(days_needed))
    msg = (f"Trend: {slope * 7:+.2f} kg/week. At this pace you'll reach {goal} kg "
           f"in ~{int(days_needed)} days (around {eta.isoformat()}).")
    return eta, msg

def recommendations(conn, profile):
    since = (date.today() - timedelta(days=7)).isoformat()
    rows = conn.execute("SELECT * FROM workouts WHERE day >= ?", (since,)).fetchall()
    total_min = sum(r["minutes"] for r in rows)
    kcal = sum(r["calories"] for r in rows)
    types = {r["exercise"] for r in rows}
    days_active = len({r["day"] for r in rows})

    weight = latest_weight(conn, profile)
    goal = profile["goal_weight_kg"]
    tips = []

    if total_min < 150:
        tips.append(f"You did {total_min:.0f} min this week. WHO recommends 150+ min of "
                    f"moderate activity - add {150 - total_min:.0f} more minutes.")
    else:
        tips.append(f"Great! {total_min:.0f} min this week meets the 150 min guideline.")

    if days_active < 3:
        tips.append("Spread workouts over at least 3-4 days instead of cramming them.")
    if not types & {"strength", "squat", "pushup", "curl"}:
        tips.append("Add 2 strength sessions per week (squats, push-ups, curls) to keep muscle.")
    if not types & {"running", "cycling", "swimming", "walking", "hiit"}:
        tips.append("Add cardio (brisk walking, cycling or running) for heart health.")

    if goal < weight:
        tips.append("Goal = fat loss: aim for a ~400-500 kcal daily deficit "
                    f"(about {kcal / 7:.0f} kcal/day burned via workouts so far).")
    elif goal > weight:
        tips.append("Goal = weight gain: eat ~300 kcal above maintenance and prioritise strength training.")
    else:
        tips.append("Goal = maintenance: keep calories near your TDEE.")

    tips.append("Sleep 7-9 hours and drink 2-3 L of water daily for better recovery.")
    return tips

def calc_angle(a, b, c):
    """Angle at point b (degrees) formed by points a-b-c, each (x, y)."""
    import numpy as np
    a, b, c = np.array(a), np.array(b), np.array(c)
    ba, bc = a - b, c - b
    cosine = np.dot(ba, bc) / (np.linalg.norm(ba) * np.linalg.norm(bc) + 1e-9)
    return float(np.degrees(np.arccos(np.clip(cosine, -1.0, 1.0))))


class RepCounter:
    """Simple state machine: extended -> flexed -> extended = 1 rep."""

    def __init__(self, exercise):
        cfg = REP_CONFIG[exercise]
        self.start, self.peak = cfg["start"], cfg["peak"]
        self.reps = 0
        self.stage = "up"      

    def update(self, angle):
        if angle > self.start:
            if self.stage == "down":
                self.reps += 1
            self.stage = "up"
        elif angle < self.peak:
            self.stage = "down"
        return self.reps, self.stage


def run_webcam_session(exercise, camera_index=0):
    try:
        import cv2
        import mediapipe as mp
    except ImportError:
        sys.exit("Webcam mode needs: pip install opencv-python mediapipe numpy")

    mp_pose = mp.solutions.pose
    mp_draw = mp.solutions.drawing_utils
    L = mp_pose.PoseLandmark
    names = {
        "left":  {"hip": L.LEFT_HIP, "knee": L.LEFT_KNEE, "ankle": L.LEFT_ANKLE,
                  "shoulder": L.LEFT_SHOULDER, "elbow": L.LEFT_ELBOW, "wrist": L.LEFT_WRIST},
        "right": {"hip": L.RIGHT_HIP, "knee": L.RIGHT_KNEE, "ankle": L.RIGHT_ANKLE,
                  "shoulder": L.RIGHT_SHOULDER, "elbow": L.RIGHT_ELBOW, "wrist": L.RIGHT_WRIST},
    }
    joints = REP_CONFIG[exercise]["joints"]
    counter = RepCounter(exercise)

    cap = cv2.VideoCapture(camera_index)
    if not cap.isOpened():
        sys.exit("Could not open the webcam.")

    print(f"Starting {exercise} tracker. Stand so your full body/arms are visible. Press Q to finish.")
    t0 = time.time()
    with mp_pose.Pose(min_detection_confidence=0.6, min_tracking_confidence=0.6) as pose:
        while cap.isOpened():
            ok, frame = cap.read()
            if not ok:
                break
            frame = cv2.flip(frame, 1)
            h, w = frame.shape[:2]
            result = pose.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))

            feedback = "No person detected"
            if result.pose_landmarks:
                lm = result.pose_landmarks.landmark
                angles = []
                for side in ("left", "right"):
                    pts = [lm[names[side][j]] for j in joints]
                    if min(p.visibility for p in pts) > 0.5:
                        angles.append(calc_angle(*[(p.x, p.y) for p in pts]))
                if angles:
                    angle = sum(angles) / len(angles)
                    reps, stage = counter.update(angle)
                    feedback = f"Angle: {angle:3.0f}  Stage: {stage}"
                else:
                    feedback = "Move so your joints are visible"
                mp_draw.draw_landmarks(frame, result.pose_landmarks, mp_pose.POSE_CONNECTIONS)

            cv2.rectangle(frame, (0, 0), (w, 80), (30, 30, 30), -1)
            cv2.putText(frame, f"{exercise.upper()}  REPS: {counter.reps}", (15, 35),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 120), 2)
            cv2.putText(frame, feedback, (15, 68), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)
            cv2.imshow("Fit Track AI", frame)

            if cv2.waitKey(10) & 0xFF in (ord("q"), ord("Q")):
                break

    cap.release()
    cv2.destroyAllWindows()
    return counter.reps, (time.time() - t0) / 60.0


def save_workout(conn, exercise, minutes, reps, weight, source):
    kcal = calories_burned(exercise, weight, minutes)
    conn.execute(
        "INSERT INTO workouts (day, exercise, minutes, reps, calories, source) VALUES (?,?,?,?,?,?)",
        (date.today().isoformat(), exercise, minutes, reps, kcal, source),
    )
    conn.commit()
    return kcal


def cmd_profile(args):
    conn = get_db()
    conn.execute(
        "INSERT OR REPLACE INTO profile VALUES (1,?,?,?,?,?,?,?)",
        (args.name, args.age, args.sex, args.height, args.weight, args.goal_weight, args.activity),
    )
    conn.execute("INSERT OR REPLACE INTO weights VALUES (?,?)", (date.today().isoformat(), args.weight))
    conn.commit()

    b = bmi(args.weight, args.height)
    r = bmr(args.weight, args.height, args.age, args.sex)
    print(f"Profile saved for {args.name}.")
    print(f"  BMI : {b:.1f} ({bmi_category(b)})")
    print(f"  BMR : {r:.0f} kcal/day")
    print(f"  TDEE: {tdee(r, args.activity):.0f} kcal/day (maintenance)")


def cmd_log(args):
    conn = get_db()
    p = get_profile(conn)
    kcal = save_workout(conn, args.exercise, args.minutes, args.reps, latest_weight(conn, p), "manual")
    print(f"Logged {args.minutes:.0f} min of {args.exercise}: ~{kcal:.0f} kcal burned.")


def cmd_weight(args):
    conn = get_db()
    get_profile(conn)
    conn.execute("INSERT OR REPLACE INTO weights VALUES (?,?)", (date.today().isoformat(), args.kg))
    conn.commit()
    print(f"Weight {args.kg} kg recorded for {date.today().isoformat()}.")


def cmd_history(args):
    conn = get_db()
    rows = conn.execute("SELECT * FROM workouts ORDER BY id DESC LIMIT ?", (args.limit,)).fetchall()
    if not rows:
        print("No workouts logged yet.")
        return
    print(f"{'Date':<12}{'Exercise':<12}{'Min':>6}{'Reps':>6}{'kcal':>8}  Source")
    for r in rows:
        print(f"{r['day']:<12}{r['exercise']:<12}{r['minutes']:>6.0f}{(r['reps'] or 0):>6}"
              f"{r['calories']:>8.0f}  {r['source']}")


def cmd_summary(args):
    conn = get_db()
    p = get_profile(conn)
    w = latest_weight(conn, p)
    b = bmi(w, p["height_cm"])
    r = bmr(w, p["height_cm"], p["age"], p["sex"])
    since = (date.today() - timedelta(days=7)).isoformat()
    rows = conn.execute("SELECT * FROM workouts WHERE day >= ?", (since,)).fetchall()

    print(f"=== Fit Track AI summary for {p['name']} ===")
    print(f"Weight: {w} kg  (goal {p['goal_weight_kg']} kg)")
    print(f"BMI   : {b:.1f} ({bmi_category(b)})")
    print(f"TDEE  : {tdee(r, p['activity']):.0f} kcal/day")
    print(f"Last 7 days: {len(rows)} workouts, {sum(x['minutes'] for x in rows):.0f} min, "
          f"{sum(x['calories'] for x in rows):.0f} kcal burned")


def cmd_forecast(args):
    conn = get_db()
    p = get_profile(conn)
    _, msg = forecast_goal(conn, p)
    print(msg)


def cmd_recommend(args):
    conn = get_db()
    p = get_profile(conn)
    print("Your personalised recommendations:")
    for i, tip in enumerate(recommendations(conn, p), 1):
        print(f" {i}. {tip}")


def cmd_train(args):
    conn = get_db()
    p = get_profile(conn)
    reps, minutes = run_webcam_session(args.exercise, args.camera)
    kcal = save_workout(conn, args.exercise, max(minutes, 0.1), reps, latest_weight(conn, p), "webcam-ai")
    print(f"Session done: {reps} {args.exercise} reps in {minutes:.1f} min (~{kcal:.0f} kcal). Saved.")

def build_parser():
    parser = argparse.ArgumentParser(description="Fit Track AI - AI-based fitness tracker")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("profile", help="create/update your profile")
    p.add_argument("--name", required=True)
    p.add_argument("--age", type=int, required=True)
    p.add_argument("--sex", choices=["male", "female"], required=True)
    p.add_argument("--height", type=float, required=True, help="cm")
    p.add_argument("--weight", type=float, required=True, help="kg")
    p.add_argument("--goal-weight", type=float, required=True, help="kg")
    p.add_argument("--activity", choices=list(ACTIVITY_FACTORS), default="moderate")
    p.set_defaults(func=cmd_profile)

    p = sub.add_parser("log", help="log a workout manually")
    p.add_argument("--exercise", choices=list(MET_VALUES), required=True)
    p.add_argument("--minutes", type=float, required=True)
    p.add_argument("--reps", type=int, default=0)
    p.set_defaults(func=cmd_log)

    p = sub.add_parser("weight", help="log today's weight")
    p.add_argument("kg", type=float)
    p.set_defaults(func=cmd_weight)

    p = sub.add_parser("history", help="show recent workouts")
    p.add_argument("--limit", type=int, default=15)
    p.set_defaults(func=cmd_history)

    sub.add_parser("summary", help="health + weekly summary").set_defaults(func=cmd_summary)
    sub.add_parser("forecast", help="AI forecast of goal-weight date").set_defaults(func=cmd_forecast)
    sub.add_parser("recommend", help="AI weekly recommendations").set_defaults(func=cmd_recommend)

    p = sub.add_parser("train", help="webcam AI rep counter")
    p.add_argument("--exercise", choices=list(REP_CONFIG), required=True)
    p.add_argument("--camera", type=int, default=0)
    p.set_defaults(func=cmd_train)

    return parser


if __name__ == "__main__":
    args = build_parser().parse_args()
    args.func(args)