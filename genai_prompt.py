from dotenv import load_dotenv
load_dotenv()

import flask, json
import app_handlers
import functools, os
import random, string
from authlib.integrations.flask_client import OAuth


from typing import (
    Callable,
    Any
)

app = flask.Flask(__name__)
app.config['TEMPLATES_AUTO_RELOAD'] = True
app.secret_key = 'lsR409xXfc2Fuj9OnZ1c'

oauth = OAuth(app)
google = oauth.register(
    name="google",
    client_id=os.environ["GOOGLE_CLIENT_ID"],
    client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_kwargs={"scope": "openid email profile"},
)

ALLOWED_DOMAIN = "brandeis.edu"

def is_loggedin(f:Callable) -> Callable:
    @functools.wraps(f)
    def wrapper(*args, **kwargs) -> Any:
        if flask.session.get('user', None) is None:
            return flask.redirect('/instructor/login')

        return f(*args, **kwargs)

    return wrapper

def is_annotator(f:Callable) -> Callable:
    @functools.wraps(f)
    def wrapper(*args, **kwargs) -> Any:
        if flask.session.get('user', None) is None:
            return flask.redirect('/instructor/login')

        if not app_handlers.Annotators.is_annotator(flask.session['user']['id']):
            return flask.redirect('/instructor/dashboard')

        return f(*args, **kwargs)

    return wrapper

def api_is_annotator(f:Callable) -> Callable:
    '''
    Like is_annotator, but for JSON endpoints: respond with an error status
    instead of redirecting.
    '''
    @functools.wraps(f)
    def wrapper(*args, **kwargs) -> Any:
        if flask.session.get('user', None) is None:
            return flask.jsonify({'success': False, 'error': 'Not logged in.'}), 401

        if not app_handlers.Annotators.is_annotator(flask.session['user']['id']):
            return flask.jsonify({'success': False, 'error': 'Not an annotator.'}), 403

        return f(*args, **kwargs)

    return wrapper


@app.route('/', methods = ['GET'])
def home() -> str:
    if flask.session.get('user', None) is None:
        return flask.redirect('/instructor/login')

    return flask.redirect('/instructor/dashboard')

@app.route('/prompt/<assignment_id>', methods = ['GET'])
def prompt_submit(assignment_id:str) -> str:
    return flask.render_template(
        'index.html',
        info = app_handlers.PromptSave.meta(assignment_id),
        assignment_id = assignment_id
    )


@app.route('/api/prompts', methods = ['POST'])
def api_prompts() -> dict:
    resp = app_handlers.PromptSave.save_prompt_submission(
        flask.request.get_json()
    )

    return flask.jsonify(resp), (200 if resp.get('success') else 400)

@app.route('/instructor/login', methods = ['GET'])
def instructor_login() -> str:
    if flask.session.get('user', None) is not None:
        return flask.redirect('/instructor/dashboard')

    return flask.render_template('login.html')

@app.route('/api/instructor/login', methods = ['POST'])
def api_instructor_login() -> tuple:
    resp = app_handlers.Users.validate_login(
        flask.request.get_json()
    )

    if resp['status']:
        flask.session.clear()
        flask.session['user'] = resp['payload']
        flask.session.permanent = True

        return flask.jsonify({"status": "ok"}), 200

    return flask.jsonify({"error": resp['message']}), 401

@app.route('/api/instructor/new-course', methods = ['POST'])
def api_instructor_new_course() -> tuple:
    resp = app_handlers.Courses.create_course(
        flask.session['user']['id'],
        flask.request.get_json()
    )
    return flask.jsonify(resp)

@app.route('/api/instructor/new-assignment', methods = ['POST'])
def api_instructor_new_assignment() -> tuple:
    resp = app_handlers.Assignments.create_assignment(
        flask.session['user']['id'],
        flask.request.get_json()
    )
    return flask.jsonify(resp)

@app.route('/api/instructor/update-assignment', methods = ['POST'])
@is_loggedin
def api_instructor_update_assignment() -> tuple:
    payload = flask.request.get_json()
    resp = app_handlers.Assignments.update_assignment(
        flask.session['user']['id'],
        payload['assignment_id'],
        payload['name']
    )
    return flask.jsonify(resp), 200 if resp.get('success') else 400

@app.route('/api/instructor/delete-assignment', methods = ['POST'])
@is_loggedin
def api_instructor_delete_assignment() -> tuple:
    payload = flask.request.get_json(silent=True) or {}
    resp = app_handlers.Assignments.delete_assignment(
        flask.session['user']['id'],
        payload.get('assignment_id')
    )
    return flask.jsonify(resp), 200 if resp.get('success') else 400

@app.route('/api/instructor/delete-course', methods = ['POST'])
@is_loggedin
def api_instructor_delete_course() -> tuple:
    payload = flask.request.get_json(silent=True) or {}
    resp = app_handlers.Courses.delete_course(
        flask.session['user']['id'],
        payload.get('course_id')
    )
    return flask.jsonify(resp), 200 if resp.get('success') else 400

@app.route('/api/instructor/prompt/<submission_id>', methods = ['GET'])
@is_loggedin
def api_instructor_prompt(submission_id:str) -> tuple:
    resp = app_handlers.PromptSave.get_log(
        flask.session['user']['id'],
        submission_id
    )
    return flask.jsonify(resp), (200 if resp.get('success') else 404)

@app.route('/instructor/dashboard', methods = ['GET'])
@is_loggedin
def instructor_dashboard() -> str:
    course_id = flask.request.args.get('course')
    assignment_id = flask.request.args.get('assignment')
    return flask.render_template(
        'dashboard.html',
        user = flask.session['user']['data'],
        active_view = 'logs',
        is_annotator = app_handlers.Annotators.is_annotator(
            flask.session['user']['id']
        ),
        side_bar_data = app_handlers.Courses.get_courses(
            flask.session['user']['id'],
            flask.request.host_url,
            course_id = course_id,
            assignment_id = assignment_id
        ),
    )

@app.route('/annotate', methods = ['GET'])
@is_annotator
def annotate_dashboard() -> str:
    return flask.render_template(
        'annotate.html',
        user = flask.session['user']['data'],
        active_view = 'annotate',
        is_annotator = True,
        annotate_data = app_handlers.Annotation.get_courses(
            course_id = flask.request.args.get('course'),
            assignment_id = flask.request.args.get('assignment'),
        ),
        tags = app_handlers.Annotation.list_tags(),
    )

def _annotation_response(resp:dict, missing_status:int = 400) -> tuple:
    return flask.jsonify(resp), (200 if resp.get('success') else missing_status)

@app.route('/api/annotate/log/<log_id>', methods = ['GET'])
@api_is_annotator
def api_annotate_log(log_id:str) -> tuple:
    return _annotation_response(
        app_handlers.Annotation.get_log(flask.session['user']['id'], log_id),
        404
    )

@app.route('/api/annotate/log/<log_id>', methods = ['PUT'])
@api_is_annotator
def api_annotate_update_log(log_id:str) -> tuple:
    payload = flask.request.get_json(silent=True) or {}
    resp = app_handlers.Annotation.update_log(
        flask.session['user']['id'],
        log_id,
        payload.get('ai_log'),
        payload.get('version'),
    )
    return _annotation_response(resp, 409 if resp.get('conflict') else 400)

@app.route('/api/annotate/tags', methods = ['GET'])
@api_is_annotator
def api_annotate_tags() -> tuple:
    return flask.jsonify({'success': True, 'tags': app_handlers.Annotation.list_tags()})

@app.route('/api/annotate/tags', methods = ['POST'])
@api_is_annotator
def api_annotate_create_tag() -> tuple:
    payload = flask.request.get_json(silent=True) or {}
    return _annotation_response(
        app_handlers.Annotation.create_tag(flask.session['user']['id'], payload.get('name'))
    )

@app.route('/api/annotate/log/<log_id>/tags', methods = ['POST'])
@api_is_annotator
def api_annotate_add_tag(log_id:str) -> tuple:
    payload = flask.request.get_json(silent=True) or {}
    return _annotation_response(
        app_handlers.Annotation.add_tag(flask.session['user']['id'], log_id, payload.get('tag_id'))
    )

@app.route('/api/annotate/log/<log_id>/tags/<tag_id>', methods = ['DELETE'])
@api_is_annotator
def api_annotate_remove_tag(log_id:str, tag_id:str) -> tuple:
    return _annotation_response(
        app_handlers.Annotation.remove_tag(flask.session['user']['id'], log_id, tag_id)
    )

@app.route('/api/annotate/log/<log_id>/comments', methods = ['POST'])
@api_is_annotator
def api_annotate_add_comment(log_id:str) -> tuple:
    payload = flask.request.get_json(silent=True) or {}
    return _annotation_response(
        app_handlers.Annotation.add_comment(flask.session['user']['id'], log_id, payload.get('comment'))
    )

@app.route('/api/annotate/log/<log_id>/comments', methods = ['GET'])
@api_is_annotator
def api_annotate_comments(log_id:str) -> tuple:
    return _annotation_response(
        app_handlers.Annotation.get_comments(flask.session['user']['id'], log_id),
        404
    )

def _span_target_args(payload:dict) -> dict:
    '''
    Which span a token-level annotation is for: span_id once it exists,
    plus the selected range [start, end) (in code points) and the log
    version it was selected in, so a new span can be created.
    '''
    return {
        'span_id': payload.get('span_id'),
        'start': payload.get('start'),
        'end': payload.get('end'),
        'version': payload.get('version'),
    }

def _span_response(resp:dict) -> tuple:
    return _annotation_response(resp, 409 if resp.get('conflict') else 400)

@app.route('/api/annotate/log/<log_id>/spans/tags', methods = ['POST'])
@api_is_annotator
def api_annotate_add_span_tag(log_id:str) -> tuple:
    payload = flask.request.get_json(silent=True) or {}
    return _span_response(app_handlers.Annotation.add_span_tag(
        flask.session['user']['id'], log_id, payload.get('tag_id'), **_span_target_args(payload)
    ))

@app.route('/api/annotate/log/<log_id>/spans/<span_id>/tags/<tag_id>', methods = ['DELETE'])
@api_is_annotator
def api_annotate_remove_span_tag(log_id:str, span_id:str, tag_id:str) -> tuple:
    return _annotation_response(
        app_handlers.Annotation.remove_span_tag(flask.session['user']['id'], log_id, span_id, tag_id)
    )

@app.route('/api/annotate/log/<log_id>/spans/comments', methods = ['POST'])
@api_is_annotator
def api_annotate_add_span_comment(log_id:str) -> tuple:
    payload = flask.request.get_json(silent=True) or {}
    return _span_response(app_handlers.Annotation.add_span_comment(
        flask.session['user']['id'], log_id, payload.get('comment'), **_span_target_args(payload)
    ))

@app.route('/annotate/tasks', methods = ['GET'])
@is_annotator
def annotate_tasks() -> str:
    args = flask.request.args
    filters = {
        'course': args.get('course') or None,
        'assignment': args.get('assignment') or None,
        'tag': args.get('tag') or None,
    }

    return flask.render_template(
        'annotate_tasks.html',
        user = flask.session['user']['data'],
        active_view = 'tasks',
        is_annotator = True,
        filters = filters,
        overview = app_handlers.Annotation.task_overview(),
        tasks = app_handlers.Annotation.list_tasks(
            course_id = filters['course'],
            assignment_id = filters['assignment'],
            tag_id = filters['tag'],
            page = args.get('page', 1, type = int),
        ),
        tags = app_handlers.Annotation.list_tags(),
        start_empty = args.get('start_empty') == '1',
    )

@app.route('/annotate/start', methods = ['GET'])
@is_annotator
def annotate_start() -> Any:
    '''
    Jump to the first log nobody has annotated yet, optionally within a
    course / assignment. If every log there has been annotated, open the
    first log of the selection anyway; only if it has no logs at all, go
    back to the tasks page and say so.
    '''
    course_id = flask.request.args.get('course') or None
    assignment_id = flask.request.args.get('assignment') or None

    start = app_handlers.Annotation.first_unannotated(course_id, assignment_id) \
        or app_handlers.Annotation.first_unannotated(course_id, assignment_id, include_annotated = True)
    if start is None:
        return flask.redirect(flask.url_for(
            'annotate_tasks', start_course = course_id, start_assignment = assignment_id, start_empty = 1
        ))

    return flask.redirect(flask.url_for(
        'annotate_dashboard',
        course = start['course_id'],
        assignment = start['assignment_id'],
        log = start['log_index'],
    ))

@app.route('/instructor/logout', methods = ['GET'])
def instructor_logout() -> str:
    flask.session.clear()
    return flask.redirect('/instructor/login')

@app.route('/privacy', methods = ['GET'])
def privacy() -> str:
    return flask.render_template('privacy.html')

@app.route('/terms-of-service', methods = ['GET'])
def tos() -> str:
    return flask.render_template('tos.html')

@app.route("/login/google")
def login_google():
    redirect_uri = flask.url_for("auth_google_callback", _external=True)
    return google.authorize_redirect(redirect_uri)


@app.route("/auth/google/callback")
def auth_google_callback():
    token = google.authorize_access_token()
    userinfo = token.get("userinfo")  # parsed ID token claims

    if not userinfo:
        return "Authentication failed.", 401

    email = userinfo.get("email")
    name = userinfo.get("name")
    email_verified = userinfo.get("email_verified")
    hosted_domain = userinfo.get("hd")  # only present for Google Workspace accounts

    # Defense in depth: check both the hd claim AND the email suffix,
    # rather than trusting either alone.
    if not email_verified or hosted_domain != ALLOWED_DOMAIN or not email.endswith(f"@{ALLOWED_DOMAIN}"):
        return "<h1>Login failed</h1>", 403

    resp = app_handlers.Users.add_user_google_oauth(name, email)

    flask.session.clear()
    flask.session['user'] = resp['payload']
    flask.session.permanent = True

    return flask.redirect('/instructor/dashboard')



'''
@app.after_request
def add_header(r):
    r.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    r.headers["Pragma"] = "no-cache"
    r.headers["Expires"] = "0"
    r.headers['Cache-Control'] = 'public, max-age=0'
    r.headers.add('Access-Control-Allow-Origin', '*')
    r.headers.add('Access-Control-Allow-Headers', 'Content-Type,Authorization')
    r.headers.add('Access-Control-Allow-Methods', 'GET,PUT,POST,DELETE,OPTIONS')
    return r

'''

if __name__ == '__main__':
    app.debug = True
    app.run()