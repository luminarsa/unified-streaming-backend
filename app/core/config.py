from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Unified Streaming Platform API"
    environment: str = "development"
    api_v1_prefix: str = "/api/v1"

    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/streaming_demo"
    timezone: str = "Africa/Johannesburg"

    # Dedicated signing key for administrator JWTs. Must differ from JWT_SECRET_KEY.
    admin_jwt_secret: str = ""
    admin_session_hours: int = 12

    # TMDB
    tmdb_api_base: str = "https://api.themoviedb.org/3"
    tmdb_api_read_access_token: str = "eyJhbGciOiJIUzI1NiJ9.eyJhdWQiOiJlZDE5Nzg1YTc2ZTA3ZWY1ZTgyMGY4ZDJmOTc5ZDI5YyIsIm5iZiI6MTcwMTczMTg5Ni44OTEsInN1YiI6IjY1NmU1ZTM4ODg2MzQ4MDBhZGU0YmVjZiIsInNjb3BlcyI6WyJhcGlfcmVhZCJdLCJ2ZXJzaW9uIjoxfQ.s6KTNKs6pjyUKrt5p_VmaqHW1zZXHikmNzZyxCrTd10"
    tmdb_region: str = "US"
    tmdb_language: str = "en-US"
    tmdb_timeout_seconds: float = 40.0

    # Redis
    redis_url: str = "redis://red-dbub4i0m7kps73bsb63g:6379"

    # PayPal
    paypal_environment: str = "sandbox"
    paypal_api_timeout_seconds: float = 30.0

    # PayPal Invoicer Details
    paypal_invoicer_name: str = "Lumina"
    paypal_invoicer_email: str = ""
    paypal_business_name: str = "Lumina"
    paypal_business_phone: str = ""

    # Business address used on PayPal invoices
    paypal_business_address_line_1: str = ""
    paypal_business_address_line_2: str = ""
    paypal_business_city: str = ""
    paypal_business_state: str = ""
    paypal_business_postal_code: str = ""
    paypal_business_country_code: str = "ZA"

    # AES-256 encryption key for payment tokens.
    # Generate this once and keep it in your .env file.
    payment_encryption_key: str = ""
    # Optional old key for decrypting records during a controlled key rotation.
    payment_encryption_key_previous: str = ""

    # Card2Crypto
    card2crypto_merchant_wallet: str = ""
    public_backend_url: str = ""

    # 1Voucher: disabled by default. Use mock only for non-production testing.
    # Flash mode remains fail-closed until Flash issues Lumina credentials/docs.
    onevoucher_mode: str = "disabled"
    onevoucher_pin_fingerprint_key: str = ""
    # Fernet URL-safe base64 32-byte key. Keep private and stable.
    onevoucher_pin_encryption_key: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        case_sensitive=False,
    )


settings = Settings()
