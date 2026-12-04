"""Authentication and role-based access control utilities."""

from functools import wraps
from typing import Callable, Optional
from flask import session, redirect, url_for, request, jsonify, g
from werkzeug.security import check_password_hash, generate_password_hash

from backend.models.schema import db, User


def authenticate_user(username: str, password: str) -> Optional[User]:
    """Verify credentials and return active User or None."""
    if not username or not password:
        return None
    user = User.query.filter(
        (User.username == username.strip()) | (User.email == username.strip())
    ).first()
    if user and user.is_active and check_password_hash(user.password_hash, password):
        return user
    return None


def get_current_user() -> Optional[User]:
    """Load currently authenticated user from Flask session."""
    user_id = session.get("user_id")
    if not user_id:
        return None
    return db.session.get(User, user_id)


def login_required(view_func: Callable) -> Callable:
    """Require an authenticated user session for UI or API endpoints."""

    @wraps(view_func)
    def wrapped(*args, **kwargs):
        user = get_current_user()
        if not user or not user.is_active:
            if request.path.startswith("/api/"):
                return jsonify({"error": "Authentication required"}), 401
            return redirect(url_for("auth.login", next=request.path))
        g.current_user = user
        return view_func(*args, **kwargs)

    return wrapped


def role_required(*allowed_roles: str) -> Callable:
    """Restrict access to users holding one of the allowed roles."""

    def decorator(view_func: Callable) -> Callable:
        @wraps(view_func)
        def wrapped(*args, **kwargs):
            user = get_current_user()
            if not user or not user.is_active:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Authentication required"}), 401
                return redirect(url_for("auth.login", next=request.path))
            if user.role not in allowed_roles:
                if request.path.startswith("/api/"):
                    return jsonify({"error": "Insufficient permissions"}), 403
                return redirect(url_for("main.dashboard"))
            g.current_user = user
            return view_func(*args, **kwargs)

        return wrapped

    return decorator


def create_user(username: str, email: str, full_name: str, password: str, role: str = "viewer") -> User:
    """Create a new user with hashed password."""
    user = User(
        username=username.strip(),
        email=email.strip(),
        full_name=full_name.strip(),
        password_hash=generate_password_hash(password),
        role=role,
    )
    db.session.add(user)
    db.session.commit()
    return user
