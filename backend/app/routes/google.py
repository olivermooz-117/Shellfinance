"""Google sign-in (OAuth 2.0 authorization code flow with OpenID Connect)."""
import secrets

from authlib.integrations.flask_client import OAuth
from flask import Blueprint, current_app, redirect, url_for
from flask_jwt_extended import create_access_token, set_access_cookies
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import User

google_bp = Blueprint("google", __name__, url_prefix="/api/auth/google")


def init_google(app):
    oauth = OAuth(app)
    if app.config.get("GOOGLE_CLIENT_ID") and app.config.get("GOOGLE_CLIENT_SECRET"):
        oauth.register(
            "google",
            server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
            client_kwargs={"scope": "openid email"},
        )
    app.extensions["oauth"] = oauth


def client():
    return current_app.extensions["oauth"].create_client("google")


def back(path):
    return redirect(current_app.config["FRONTEND_URL"].rstrip("/") + path)


@google_bp.get("/login")
def login():
    if client() is None:
        return back("/login?error=google_unavailable")
    return client().authorize_redirect(url_for("google.callback", _external=True))


@google_bp.get("/callback")
def callback():
    if client() is None:
        return back("/login?error=google_unavailable")
    try:
        claims = client().authorize_access_token()["userinfo"]
    except Exception:
        current_app.logger.warning("Google sign-in failed", exc_info=True)
        return back("/login?error=google_failed")
    if not claims.get("email_verified"):
        return back("/login?error=email_unverified")

    user = User.query.filter_by(google_sub=claims["sub"]).first()
    if user is None:
        email = claims["email"].strip().lower()
        # Never auto-link by email: password sign-up does not verify addresses, so
        # someone else could have registered this one first.
        if User.query.filter_by(email=email).first():
            return back("/login?error=account_exists")
        user = User(email=email, google_sub=claims["sub"])
        user.set_password(secrets.token_urlsafe(48))
        db.session.add(user)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return back("/login?error=google_failed")

    response = back("/")
    set_access_cookies(response, create_access_token(identity=str(user.id)))
    return response
