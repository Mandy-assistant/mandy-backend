from fastapi import FastAPI, Depends
from sqlalchemy.orm import Session
from sqlalchemy import text
from app.db.session import get_db
from app.features.auth.router import authRouter
from app.features.email.router import emailRouter
from app.features.mail.router import mailRouter
from app.features.news.router import newsRouter
from app.features.push.router import pushRouter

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
app.include_router(emailRouter, prefix="/api/v1")
app.include_router(newsRouter, prefix="/api/v1")
app.include_router(mailRouter, prefix="/api/v1")
app.include_router(pushRouter, prefix="/api/v1")
