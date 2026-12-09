from enum import StrEnum


class NewsSource(StrEnum):
    HACKERNEWS = "hackernews"
    DEVTO = "devto"
    REDDIT = "reddit"
    RSS = "rss"


class NewsCategory(StrEnum):
    FRONTEND = "Frontend"
    BACKEND = "Backend"
    AI = "AI"
    MACHINE_LEARNING = "Machine Learning"
    DEVOPS = "DevOps"
    CLOUD = "Cloud"
    DATABASE = "Database"
    GENERAL = "General Technology"


SOURCE_LABELS = {
    NewsSource.HACKERNEWS: "Hacker News",
    NewsSource.DEVTO: "DEV.to",
    NewsSource.REDDIT: "Reddit",
    NewsSource.RSS: "RSS feeds",
}
