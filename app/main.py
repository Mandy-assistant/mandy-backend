from fastapi import FastAPI, Depends
from sqlalchemy.orm import Session
from sqlalchemy import text
from app.db.session import get_db
from app.features.auth.router import authRouter

import logging

app = FastAPI(title="Mandy API", description="Mandy Backend API", version="1.0.0")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

@app.get("/")
def root():
    return {"message": "Welcome to Mandy API"}


@app.get("/health")
def health_check(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))

        return {
            "status": "healthy",
            "services": {"api": "healthy", "database": "connected"},
        }

    except Exception:
        logger.exception("Database health check failed")

        return {
            "status": "unhealthy",
            "services": {"api": "healthy", "database": "disconnected"},
        }
    
app.include_router(authRouter, prefix="/api/v1")