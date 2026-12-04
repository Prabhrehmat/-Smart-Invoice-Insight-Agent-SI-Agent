"""Authentication routes (login, logout, session info)."""

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from backend.services.auth_service import authenticate_user, get_current_user

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if get_current_user():
        return redirect(url_for("main.upload_page"))

    error = None
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = authenticate_user(username, password)
        if user:
            session.clear()
            session["user_id"] = user.id
            session["username"] = user.username
            session["role"] = user.role
            next_url = request.args.get("next") or url_for("main.upload_page")
            if not next_url.startswith("/"):
                next_url = url_for("main.upload_page")
            return redirect(next_url)
        error = "Invalid username or password."

    return render_template("login.html", error=error)


@auth_bp.route("/logout", methods=["POST", "GET"])
def logout():
    session.clear()
    flash("You have been signed out.", "info")
    return redirect(url_for("auth.login"))
