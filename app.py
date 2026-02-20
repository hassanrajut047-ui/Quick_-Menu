import os
from functools import wraps
from datetime import datetime, timedelta
from flask import Flask, render_template, abort, request, redirect, url_for, session, jsonify, flash, make_response
from data import (get_restaurants, get_restaurant, update_restaurant, update_menu_item,
                  load_data, save_data, create_restaurant, get_restaurant_password,
                  set_restaurant_password, verify_restaurant_password, generate_random_password)
from QRD import generate_qr, delete_qr
import analytics

# Configuration
app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET", "dev-secret-key")
MASTER_PASSWORD = os.environ.get("MASTER_PASSWORD", "MasterAdmin123!")
RESTAURANT_DEFAULT_THEME = os.environ.get("RESTAURANT_DEFAULT_THEME", "default")
BASE_URL = os.environ.get('BASE_URL', 'http://127.0.0.1:5000').rstrip('/')


# ==================== SECURITY HEADERS ====================

def no_cache_headers(response):
    """Add headers to prevent browser caching of protected pages"""
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response


# ==================== AUTHENTICATION DECORATORS ====================

def restaurant_admin_required(f):
    """Require login for specific restaurant OR master admin access."""
    @wraps(f)
    def decorated(slug, *args, **kwargs):
        if session.get('admin_slug') == slug:
            return f(slug, *args, **kwargs)
        if session.get('is_master'):
            return f(slug, *args, **kwargs)
        return redirect(url_for("admin_login", slug=slug, next=request.path))
    return decorated


def master_admin_required(f):
    """Require master admin access ONLY via /master/login (not restaurant login)."""
    @wraps(f)
    def decorated(*args, **kwargs):
        # Must be master AND must have logged in via master login (admin_slug is None)
        if not session.get('is_master') or session.get('admin_slug') is not None:
            flash('Access denied. Master credentials required.', 'error')
            return redirect(url_for("master_login", next=request.path))
        return f(*args, **kwargs)
    return decorated


# ==================== AUTHENTICATION ROUTES ====================

@app.route("/admin/<slug>/login", methods=["GET", "POST"])
def admin_login(slug):
    """Restaurant-specific login page."""
    restaurant = get_restaurant(slug)
    if not restaurant:
        abort(404)

    next_url = request.args.get("next") or url_for("menu", slug=slug)

    if request.method == "POST":
        pw = request.form.get("password")

        # Check if it's the restaurant's password
        if verify_restaurant_password(slug, pw):
            # Regular admin login - clear any existing session first
            session.clear()
            session['admin_slug'] = slug
            session['is_master'] = False
            flash(f'Welcome to {restaurant["name"]} Admin Panel!', 'success')
            return redirect(next_url)

        # Check if it's master password - BUT only for restaurant access, NOT master dashboard
        elif pw == MASTER_PASSWORD:
            session.clear()
            session['admin_slug'] = slug
            session['is_master'] = True
            # Set flag to indicate this is restaurant-level master, not global master
            session['restaurant_master'] = True
            flash(f'Master Access: {restaurant["name"]}', 'warning')
            return redirect(next_url)

        else:
            return render_template("admin_login.html", error="Invalid password",
                                   slug=slug, restaurant=restaurant, is_master=False)

    return render_template("admin_login.html", error=None, slug=slug,
                           restaurant=restaurant, is_master=False)


@app.route("/master/login", methods=["GET", "POST"])
def master_login():
    """Master admin login to access all restaurants."""
    next_url = request.args.get("next") or url_for("home")

    if request.method == "POST":
        pw = request.form.get("password")
        if pw == MASTER_PASSWORD:
            session.clear()  # Clear any existing session first
            session['is_master'] = True
            session['admin_slug'] = None  # No specific restaurant - this is global master
            session['restaurant_master'] = False  # This is global master
            flash('Master Admin Access Granted', 'success')
            return redirect(next_url)
        return render_template("admin_login.html", error="Invalid master password",
                               slug=None, restaurant=None, is_master=True)

    return render_template("admin_login.html", error=None, slug=None,
                           restaurant=None, is_master=True)


@app.route("/admin/logout", methods=["GET", "POST"])
def admin_logout():
    """Secure logout that completely clears session and prevents caching."""
    # Clear all session data completely
    session.clear()

    # Create response with no-cache headers
    if request.method == "POST" or request.is_json:
        response = jsonify({'success': True, 'message': 'Logged out successfully'})
    else:
        flash('Logged out successfully', 'info')
        response = make_response(redirect(url_for("home")))

    # Add cache-busting headers to prevent browser back button showing cached pages
    response = no_cache_headers(response)

    # Clear session cookie explicitly
    response.delete_cookie('session')

    return response


# ==================== PASSWORD MANAGEMENT ====================

@app.route("/admin/<slug>/change-password", methods=["GET", "POST"])
@restaurant_admin_required
def change_password(slug):
    """Allow restaurant admin to change their password."""
    restaurant = get_restaurant(slug)
    if not restaurant:
        abort(404)

    is_master = session.get('is_master')

    if request.method == "POST":
        current_pw = request.form.get("current_password")
        new_pw = request.form.get("new_password")
        confirm_pw = request.form.get("confirm_password")

        if not is_master:
            if not verify_restaurant_password(slug, current_pw):
                return render_template("change_password.html", slug=slug,
                                       restaurant=restaurant, is_master=is_master,
                                       error="Current password is incorrect")

        if len(new_pw) < 6:
            return render_template("change_password.html", slug=slug,
                                   restaurant=restaurant, is_master=is_master,
                                   error="Password must be at least 6 characters")

        if new_pw != confirm_pw:
            return render_template("change_password.html", slug=slug,
                                   restaurant=restaurant, is_master=is_master,
                                   error="New passwords do not match")

        if set_restaurant_password(slug, new_pw):
            flash('Password changed successfully!', 'success')
            return redirect(url_for("admin_panel", slug=slug))
        else:
            return render_template("change_password.html", slug=slug,
                                   restaurant=restaurant, is_master=is_master,
                                   error="Failed to update password")

    return render_template("change_password.html", slug=slug,
                           restaurant=restaurant, is_master=is_master, error=None)


@app.route("/admin/<slug>/reset-password", methods=["POST"])
@restaurant_admin_required
def reset_password(slug):
    """Master admin can reset restaurant password to random."""
    if not session.get('is_master'):
        flash('Only master admin can reset passwords', 'error')
        return redirect(url_for("admin_panel", slug=slug))

    restaurant = get_restaurant(slug)
    if not restaurant:
        abort(404)

    new_password = generate_random_password()
    if set_restaurant_password(slug, new_password):
        flash(f'Password reset! New password: {new_password}', 'warning')
    else:
        flash('Failed to reset password', 'error')

    return redirect(url_for("admin_panel", slug=slug))


# ==================== PUBLIC ROUTES ====================

@app.route("/")
def home():
    restaurants = get_restaurants()
    links = "".join([f"<li><a href='/{slug}'>{r['name']}</a></li>" for slug, r in restaurants.items()])

    # ONLY show master dashboard link if:
    # 1. User is master (is_master=True)
    # 2. User logged in via /master/login (admin_slug is None)
    # 3. User is NOT a restaurant-level master (restaurant_master is False/None)
    if session.get('is_master') and session.get('admin_slug') is None and not session.get('restaurant_master'):
        links += f"<li><a href='{url_for('master_dashboard')}'>🔐 Master Dashboard</a></li>"

    # MASTER LOGIN LINK IS NOW HIDDEN - only accessible by directly typing /master/login URL
    # This prevents regular admins from knowing about the master control system

    return f"<h2>QR Menu SaaS</h2><ul>{links}</ul>"


@app.route("/<slug>")
def menu(slug):
    restaurant = get_restaurant(slug)
    if not restaurant:
        abort(404)

    table_num = request.args.get('table', type=int)
    analytics.record_scan(slug)
    qr_path = generate_qr(slug)

    return render_template(
        "menu.html",
        restaurant=restaurant,
        qr_image=qr_path,
        table_num=table_num
    )


@app.route('/api/<slug>/item/<int:index>/click', methods=['POST'])
def api_click(slug, index):
    analytics.record_click(slug, index)
    return jsonify({'ok': True})


@app.route('/api/<slug>/click', methods=['POST'])
def api_click_generic(slug):
    analytics.record_click(slug, None)
    return jsonify({'ok': True})


# ==================== ADMIN PANEL ROUTES ====================

@app.route("/admin/<slug>")
@restaurant_admin_required
def admin_panel(slug):
    restaurant = get_restaurant(slug)
    if not restaurant:
        abort(404)

    is_master = session.get('is_master', False)
    response = make_response(render_template("admin.html", restaurant=restaurant, slug=slug, is_master=is_master))
    return no_cache_headers(response)


# Alias for templates that reference admin_dashboard instead of admin_panel
@app.route("/admin/<slug>/dashboard")
@restaurant_admin_required
def admin_dashboard(slug):
    """Alias for admin_panel to support templates referencing admin_dashboard."""
    return admin_panel(slug)


@app.route("/admin/<slug>/analytics")
@restaurant_admin_required
def admin_analytics(slug):
    restaurant = get_restaurant(slug)
    if not restaurant:
        abort(404)

    now = datetime.utcnow() + timedelta(hours=5)
    report = analytics.get_monthly_summary(slug, now.year, now.month)

    month_names = ["", "January", "February", "March", "April", "May", "June",
                   "July", "August", "September", "October", "November", "December"]
    report['month_name'] = month_names[report['month']]

    for it in report['top_items']:
        idx = it['index']
        if idx is None:
            it['name'] = 'General'
        else:
            try:
                it['name'] = restaurant['menu'][idx]['name']
            except Exception:
                it['name'] = f'Item {idx}'

    is_master = session.get('is_master', False)
    response = make_response(render_template('admin_analytics.html', restaurant=restaurant,
                           report=report, slug=slug, is_master=is_master))
    return no_cache_headers(response)


@app.route("/admin/<slug>/tables")
@restaurant_admin_required
def admin_tables(slug):
    restaurant = get_restaurant(slug)
    if not restaurant:
        abort(404)

    tables = restaurant.get('tables', [])
    is_master = session.get('is_master', False)
    response = make_response(render_template('admin_tables.html', restaurant=restaurant,
                           slug=slug, tables=tables, is_master=is_master))
    return no_cache_headers(response)


@app.route("/admin/<slug>/tables/add", methods=["POST"])
@restaurant_admin_required
def admin_add_table(slug):
    restaurant = get_restaurant(slug)
    if not restaurant:
        abort(404)

    table_num = request.form.get('table_num', type=int)
    if not table_num or table_num < 1:
        flash('Invalid table number')
        return redirect(url_for('admin_tables', slug=slug))

    existing = [t for t in restaurant.get('tables', []) if t['num'] == table_num]
    if existing:
        flash(f'Table {table_num} already exists')
        return redirect(url_for('admin_tables', slug=slug))

    qr_path = generate_qr(slug, table_num)

    if 'tables' not in restaurant:
        restaurant['tables'] = []
    restaurant['tables'].append({
        'num': table_num,
        'qr_path': qr_path
    })
    restaurant['tables'].sort(key=lambda x: x['num'])

    update_restaurant(slug, restaurant)
    flash(f'Table {table_num} QR generated successfully')
    return redirect(url_for('admin_tables', slug=slug))


@app.route("/admin/<slug>/tables/delete/<int:table_num>")
@restaurant_admin_required
def admin_delete_table(slug, table_num):
    restaurant = get_restaurant(slug)
    if not restaurant:
        abort(404)

    tables = restaurant.get('tables', [])
    restaurant['tables'] = [t for t in tables if t['num'] != table_num]

    delete_qr(slug, table_num)
    update_restaurant(slug, restaurant)
    flash(f'Table {table_num} deleted')
    return redirect(url_for('admin_tables', slug=slug))


# ==================== MASTER ADMIN DASHBOARD ====================

@app.route("/master/dashboard")
@master_admin_required
def master_dashboard():
    """Master admin view of all restaurants."""
    restaurants = get_restaurants()
    response = make_response(render_template("master_dashboard.html", restaurants=restaurants))
    return no_cache_headers(response)


# ==================== API ROUTES ====================

@app.route('/signup', methods=['POST'])
def signup():
    """Public signup endpoint to create a new restaurant."""
    data = request.get_json() or {}
    slug = data.get('slug')
    if not slug:
        return jsonify({'error': 'slug required'}), 400

    if load_data().get(slug):
        return jsonify({'error': 'slug already exists'}), 400

    theme = data.get('theme') or RESTAURANT_DEFAULT_THEME
    admin_password = data.get('admin_password') or generate_random_password()

    restaurant = {
        'name': data.get('name', slug),
        'name_ur': data.get('name_ur', ''),
        'whatsapp': data.get('whatsapp', ''),
        'admin_password': admin_password,
        'menu': data.get('menu', []),
        'theme': theme
    }

    result = create_restaurant(slug, restaurant, default_theme=RESTAURANT_DEFAULT_THEME)

    if not result or not result.get('success'):
        return jsonify({'error': 'creation failed'}), 500

    return jsonify({
        'ok': True,
        'slug': slug,
        'theme': theme,
        'admin_password': result['admin_password']
    }), 201


@app.route('/api/<slug>/theme', methods=['POST'])
@restaurant_admin_required
def api_set_theme(slug):
    data = request.get_json() or {}
    theme = data.get('theme')
    if theme not in (None, 'default', 'traditional'):
        return jsonify({'error': 'invalid theme'}), 400

    from data import set_restaurant_theme
    success = set_restaurant_theme(slug, theme if theme != 'default' else 'default')
    if not success:
        return jsonify({'error': 'not found'}), 404
    return jsonify({'ok': True})


@app.route("/api/<slug>/menu")
def api_get_menu(slug):
    restaurant = get_restaurant(slug)
    if not restaurant:
        return jsonify({"error": "not found"}), 404
    return jsonify(restaurant)


@app.route("/api/<slug>/item/<int:index>/update", methods=["POST"])
@restaurant_admin_required
def api_update_item(slug, index):
    data = request.get_json() or {}
    allowed = {"price", "is_available", "is_chefs_special", "name", "name_ur", "image_url", "category"}
    fields = {k: v for k, v in data.items() if k in allowed}

    if "is_available" in fields and isinstance(fields["is_available"], str):
         fields["is_available"] = fields["is_available"].lower() in ("1", "true", "yes", "on")

    if "is_chefs_special" in fields and isinstance(fields["is_chefs_special"], str):
         fields["is_chefs_special"] = fields["is_chefs_special"].lower() in ("1", "true", "yes", "on")

    success = update_menu_item(slug, index, fields)
    if not success:
        return jsonify({"error": "update failed"}), 400
    return jsonify({"ok": True})


if __name__ == "__main__":
    import os
    port = int(os.environ.get("PORT", 5000))
    app.run(host='0.0.0.0', port=port, debug=False)