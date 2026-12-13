
from fastapi import FastAPI

app = FastAPI(
    title="FitTrack AI",
    description="AI Fitness Tracking Application",
    version="1.0"
)

@app.get("/")
def home():
    return {
        "app": "FitTrack AI",
        "status": "running",
        "message": "Welcome to FitTrack AI"
    }

@app.get("/health")
def health():
    return {"status": "healthy"}

@app.get("/exercises")
def exercises():
    return {
        "exercises": [
            "squat",
            "pushup",
            "curl",
            "shoulder_press",
            "arm_raise",
            "jumping_jacks",
            "side_leg_raise",
            "knee_raise"
        ]
    }
