"""Private, opt-in staff illness reporting and human-reviewed return-to-work records."""
from datetime import date, datetime, timedelta, timezone
import secrets
from flask import abort, flash, make_response, redirect, render_template, request, session, url_for
from waiver_eligibility import uk_today
from staff_permissions import permissions

SSOW = "CP-HS-SSOW-RTW-01 / draft v2 (31 December 2026)"
RAMS_REFERENCE = "Face Painting – Health & Safety Risk Assessment, sections 4–5, A1/A5/A8 (illness controls revised 31 December 2026)"
RAMS_CHECKS = {
    "infection": "Reviewed infection exclusions and close-contact risks. Staff with suspected respiratory infection and fever or who feel too unwell must stay away until well and fever-free; suspected infectious vomiting/diarrhoea requires at least 48 hours since the last episode. Follow disease-specific guidance.",
    "fitness": "Assessed the worker’s fitness individually, including application, vision, concentration, coordination and safe travel. Stop affected duties where illness or treatment effects impair safety; seek appropriate advice if uncertain.",
    "controls": "Considered suitable competent cover, safe alternative duties, or suspending/cancelling the activity where risk cannot be controlled. Agree restrictions and a review date where appropriate.",
    "event": "Reviewed applicable ventilation, hand hygiene, cough etiquette and pre-event checks (A1/A5/A8). Actual venue controls must still be verified before attendance or resuming face painting.",
}
ABSENCE_TYPES = {"illness":"Illness","injury":"Injury","other":"Other health-related absence"}
STATUS = {
    "reported": "Not attending / absence reported",
    "pending": "Awaiting review — not cleared",
    "green": "Fit for normal duties",
    "amber": "Restricted duties only",
    "red": "Not fit to return",
}
QUESTIONS = (
    ("exclusion_clear", "Are applicable infection exclusion periods met and any close-contact infection risk controlled?"),
    ("normal_safe", "Can you perform your normal duties safely, including concentration, vision, coordination and mobility?"),
    ("travel_safe", "Can you travel safely for the proposed duties?"),
    ("restricted_safe", "Could agreed restricted duties be performed safely (if needed)?"),
)
ANSWERS = {"yes": "Yes", "no": "No", "unsure": "Not sure"}
DUTIES = {
    "painting": "Face painting / glitter — vision, hand control and safe application",
    "contact": "Close contact / customer care — infection control and responding to distress",
    "travel": "Travel / driving — alertness, vision and safe movement",
    "handling": "Set-up / pack-down — lifting, balance and equipment",
    "admin": "Till / administration — accurate system use and safe workload",
    "hygiene": "Cleaning / emergencies — hygiene procedures and competent cover",
}
DUTY_RESULTS = {"safe": "Safe for assigned duties", "na": "Not part of normal role", "restricted": "Excluded under agreed restrictions", "unresolved": "Unsafe / uncertain"}
ABSENCE_LOG = {"recorded": "Recorded in Connecteam", "outstanding": "Outstanding", "na": "Not applicable"}
EVIDENCE = {"considered": "Recommendations considered", "na": "Not applicable", "outstanding": "Advice / evidence outstanding"}
VENUE = {"verified": "Applicable checks verified", "before_event": "Verify before event attendance", "na": "No venue duties proposed", "unresolved": "Safety controls unresolved"}
CONTROLS = {
    "remote": "Remote administrative duties only",
    "shorter": "Shorter shifts / additional breaks",
    "no_paint": "No close-contact face painting",
    "no_lifting": "No lifting or set-up/pack-down",
    "support": "Additional competent support",
}

def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)

def define_models(db):
    class StaffReturnPolicy(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        enabled = db.Column(db.Boolean, nullable=False, default=False)
        retention_days = db.Column(db.Integer, nullable=False)
        approved_at = db.Column(db.DateTime, nullable=False)
        privacy_notice_version = db.Column(db.String(100), nullable=False)

    class StaffReturnRecord(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        staff_id = db.Column(db.Integer, db.ForeignKey("pos_staff.id"), nullable=False, index=True)
        created_at = db.Column(db.DateTime, nullable=False, default=now)
        absence_start = db.Column(db.Date, nullable=False)
        absence_type = db.Column(db.String(12), nullable=False)
        requested_review_date = db.Column(db.Date)
        agreed_review_date = db.Column(db.Date)
        absence_log = db.Column(db.String(15))
        assessment = db.Column(db.JSON)
        kind = db.Column(db.String(10), nullable=False)
        status = db.Column(db.String(12), nullable=False)
        answers = db.Column(db.JSON)
        submitted_by_owner = db.Column(db.String(200))
        accuracy_state = db.Column(db.String(15))
        accuracy_responded_at = db.Column(db.DateTime)
        accuracy_comment = db.Column(db.String(500))
        ssow_version = db.Column(db.String(100), nullable=False)
        privacy_notice_version = db.Column(db.String(100), nullable=False)
        reviewed_at = db.Column(db.DateTime)
        reviewed_by = db.Column(db.String(200))
        review_date = db.Column(db.Date)
        controls = db.Column(db.JSON)
        duty_plan = db.Column(db.String(300))
        worker_acknowledged_at = db.Column(db.DateTime)
        review_notes = db.Column(db.JSON)
        rams_checks = db.Column(db.JSON)
        rams_reference = db.Column(db.String(250))
    return StaffReturnPolicy, StaffReturnRecord

def register(app, db, models, access, admin_required):
    Policy, Record = models
    Staff = access.Staff

    def policy():
        return db.session.get(Policy, 1)

    def latest(staff_id):
        return Record.query.filter_by(staff_id=staff_id).order_by(Record.id.desc()).first()

    def dashboard_status():
        # Owner-only, count only the most recent record per active employee.
        # No names, dates, health declarations or comments leave the private workflow.
        if session.get("pos_staff_id") or not session.get("admin_authenticated"):
            return None
        config = policy()
        if not config:
            return None
        latest_ids = db.select(db.func.max(Record.id)).group_by(Record.staff_id)
        rows = db.session.execute(db.select(Record.status, db.func.count(Record.id))
            .join(Staff, Staff.id == Record.staff_id)
            .where(Staff.enabled.is_(True), Record.id.in_(latest_ids))
            .group_by(Record.status)).all()
        counts = dict(rows)
        return {"off": sum(counts.get(x,0) for x in ("reported","pending","red")),
                "reported": counts.get("reported",0), "pending": counts.get("pending",0),
                "red": counts.get("red",0), "restricted": counts.get("amber",0),
                "enabled": config.enabled}

    app.extensions["staff_return_dashboard"] = dashboard_status

    def locked_staff(staff_id):
        staff = Staff.query.filter_by(id=staff_id).with_for_update().first()
        if not staff: abort(404)
        return staff

    def owner():
        if session.get("pos_staff_id") or not session.get("admin_authenticated"): abort(403)

    def show(**kwargs):
        response = make_response(render_template("staff_return_to_work.html", csrf=session.setdefault("client_csrf", secrets.token_urlsafe(32)),
            status_labels=STATUS, questions=QUESTIONS, answer_labels=ANSWERS, control_labels=CONTROLS,
            today=uk_today(), ssow=SSOW, rams_checks=RAMS_CHECKS, rams_reference=RAMS_REFERENCE, duties=DUTIES, duty_results=DUTY_RESULTS, absence_log_labels=ABSENCE_LOG, evidence_labels=EVIDENCE, venue_labels=VENUE, absence_types=ABSENCE_TYPES, **kwargs))
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    @app.after_request
    def private_response(response):
        if request.path.startswith("/admin/staff/return-to-work"):
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    def parsed_date(field, minimum=None, maximum=None):
        value = request.form.get(field, "")
        try:
            result = date.fromisoformat(value)
            if result.isoformat() != value: raise ValueError()
        except ValueError:
            raise ValueError("Enter a valid date.")
        if (minimum and result < minimum) or (maximum and result > maximum):
            raise ValueError("Check the dates and try again.")
        return result

    def stale(record):
        return request.form.get("previous_id") != str(record.id if record else 0)

    def add_note(row, value, author, required=False):
        note=(value or "").strip()
        if not note:
            if required: raise ValueError("Enter a work-related note.")
            return
        entries=list(row.review_notes or [])
        if len(note)>500 or len(entries)>=100:
            raise ValueError("Use 1–500 characters. Each record supports up to 100 notes.")
        row.review_notes=entries+[{"text":note,"author":author,"date":now().strftime("%d/%m/%Y %H:%M UTC")}]

    def route_back():
        return redirect(url_for("staff_return_to_work"))

    @app.route("/admin/staff/return-to-work", methods=["GET", "POST"])
    @access.required
    def staff_return_to_work():
        config = policy()
        if not session.get("pos_staff_id"):
            owner()
            if request.method != "GET": abort(405)
            people = {p.id: p for p in Staff.query.order_by(Staff.name).all()}
            history = Record.query.order_by(Record.id.desc()).all()
            current = {}
            for row in history:
                current.setdefault(row.staff_id, row)
            due = {r.id for r in history if config and (r.reviewed_at or r.created_at) <= now()-timedelta(days=config.retention_days)}
            removable = {r.id for r in history if r.id in due and (current[r.staff_id].id != r.id or (r.status in ("green","red") and (r.status != "red" or not people[r.staff_id].enabled) and sum(x.staff_id==r.staff_id for x in history)==1))}
            eligible = [person for person in people.values() if person.enabled and "return_to_work" in permissions(person)]
            return show(is_owner=True, config=config, people=people, history=history, current=current, due=due, removable=removable, eligible=eligible)
        person = access.staff()
        if not person or not person.enabled: abort(403)
        if request.method == "POST":
            access.check()
            if not config or not config.enabled: abort(403)
            person = locked_staff(person.id)
            if not person.enabled: abort(403)
            current = latest(person.id)
            if stale(current):
                db.session.rollback()
                return "This record has changed. Refresh before submitting.", 409
            action = request.form.get("action")
            if action == "confirm_accuracy":
                if not current or current.status not in ("reported","pending") or not current.submitted_by_owner or current.accuracy_state!="waiting":
                    db.session.rollback();return "This submission is no longer awaiting accuracy confirmation.",409
                response=request.form.get("accuracy")
                comment=request.form.get("accuracy_comment","").strip()
                if response not in ("confirmed","correction") or len(comment)>500 or (response=="correction" and not comment):
                    db.session.rollback();flash("Select whether the information is accurate; explain any correction in a work-related comment.","error");return route_back()
                try:
                    add_note(current,comment,person.name)
                except ValueError as exc:
                    db.session.rollback();flash(str(exc),"error");return route_back()
                current.accuracy_state=response
                current.accuracy_responded_at=now()
                current.accuracy_comment=comment or None
                db.session.commit()
                flash(("Accuracy confirmed. Your absence remains recorded; request a return review when ready." if current.status=="reported" else "Accuracy confirmed. Await the reviewed decision.") if response=="confirmed" else "Correction requested. You are not cleared to work.","success")
                return route_back()
            elif action == "note":
                if not current: abort(400)
                try:
                    add_note(current,request.form.get("note"),person.name,required=True)
                except ValueError as exc:
                    db.session.rollback();flash(str(exc),"error");return route_back()
            elif action == "acknowledge":
                if not current or current.status not in ("green","amber","red"): abort(400)
                if current.worker_acknowledged_at is None:
                    current.worker_acknowledged_at = now()
            else:
                if action not in ("report","request"): abort(400)
                try:
                    # A review of an existing open absence inherits the original date and category
                    # on the server, regardless of any submitted replacement values.
                    ongoing = action=="request" and current and current.status in ("reported","pending","red","amber")
                    if ongoing:
                        start=current.absence_start
                        absence_type=current.absence_type
                    else:
                        start=parsed_date("absence_start",maximum=uk_today())
                        absence_type=request.form.get("absence_type")
                        if absence_type not in ABSENCE_TYPES: raise ValueError("Choose illness, injury or other health-related absence.")
                    if request.form.get("confirm") != "yes":
                        raise ValueError("Confirm the statement before submitting.")
                    if action == "report":
                        if current and current.status == "reported":
                            raise ValueError("An absence report is already recorded. Contact the reviewer or request a return review when ready.")
                        row = Record(staff_id=person.id, kind="report", status="reported", absence_start=start, absence_type=absence_type,
                            ssow_version=SSOW, privacy_notice_version=config.privacy_notice_version)
                    else:
                        if current and current.status == "reported" and current.submitted_by_owner and current.accuracy_state!="confirmed":
                            raise ValueError("Confirm the owner’s absence report or request corrections first.")
                        if current and current.status == "pending":
                            raise ValueError("A request is already awaiting review. Report a change if you become unwell again.")
                        requested_review = parsed_date("requested_review_date", minimum=max(start,uk_today()))
                        answers = {key:request.form.get(key) for key,_ in QUESTIONS}
                        if any(v not in ANSWERS for v in answers.values()):
                            raise ValueError("Answer each question, including Not sure if appropriate.")
                        row = Record(staff_id=person.id, kind="request", status="pending", absence_start=start, absence_type=absence_type,
                            absence_log=current.absence_log if ongoing else None,
                            requested_review_date=requested_review, answers=answers, ssow_version=SSOW,
                            privacy_notice_version=config.privacy_notice_version)
                    add_note(row,request.form.get("note"),person.name)
                    db.session.add(row)
                except ValueError as exc:
                    db.session.rollback(); flash(str(exc),"error"); return route_back()
            db.session.commit()
            flash("Saved privately. A return request is not authorisation to work.","success")
            return route_back()
        history = Record.query.filter_by(staff_id=person.id).order_by(Record.id.desc()).all()
        return show(is_owner=False, config=config, history=history, current=history[0] if history else None)

    @app.post("/admin/staff/return-to-work/on-behalf/<int:staff_id>")
    @admin_required
    def admin_return_to_work_on_behalf(staff_id):
        owner();access.check()
        config=policy()
        if not config or not config.enabled: abort(403)
        person=locked_staff(staff_id)
        if not person.enabled or "return_to_work" not in permissions(person): abort(403)
        current=latest(person.id)
        if stale(current):
            db.session.rollback();return "This record changed. Refresh before submitting.",409
        if request.form.get("action")=="report":
            try:
                if current and current.status=="reported" and current.accuracy_state!="correction":
                    raise ValueError("An absence is already recorded.")
                if request.form.get("reported")!="yes":
                    raise ValueError("Confirm the staff member has reported the absence to you.")
                start=parsed_date("absence_start",maximum=uk_today())
                absence_type=request.form.get("absence_type")
                if absence_type not in ABSENCE_TYPES: raise ValueError("Choose a valid absence category.")
                row=Record(staff_id=person.id,kind="report",status="reported",absence_start=start,absence_type=absence_type,
                    ssow_version=SSOW,privacy_notice_version=config.privacy_notice_version,
                    submitted_by_owner=access.actor(),accuracy_state="waiting")
                add_note(row,request.form.get("note"),access.actor())
                db.session.add(row);db.session.commit()
                flash("Absence recorded and flagged on the owner dashboard. Staff member can confirm the details when able.","success")
            except ValueError as exc:
                db.session.rollback();flash(str(exc),"error")
            return route_back()
        if current and current.status=="reported" and current.submitted_by_owner and current.accuracy_state!="confirmed":
            db.session.rollback();return "Confirm or correct the initial absence record before submitting a return review.",409
        if current and current.status=="pending" and not (current.submitted_by_owner and current.accuracy_state=="correction"):
            db.session.rollback();return "A request is already awaiting confirmation or review.",409
        try:
            if request.form.get("discussed")!="yes":
                raise ValueError("Confirm you discussed this information privately with the staff member.")
            ongoing=current and current.status in ("reported","pending","red","amber")
            correcting=bool(ongoing and current.submitted_by_owner and current.accuracy_state=="correction")
            if ongoing and not correcting:
                start=current.absence_start;absence_type=current.absence_type
            else:
                start=parsed_date("absence_start",maximum=uk_today())
                absence_type=request.form.get("absence_type")
                if absence_type not in ABSENCE_TYPES: raise ValueError("Choose a valid absence category.")
            requested_review=parsed_date("requested_review_date",minimum=max(start,uk_today()))
            answers={k:request.form.get(k) for k,_ in QUESTIONS}
            if any(v not in ANSWERS for v in answers.values()): raise ValueError("Record an answer to each question, including Not sure when applicable.")
            row=Record(staff_id=person.id,kind="request",status="pending",absence_start=start,absence_type=absence_type,
                absence_log=current.absence_log if ongoing and start==current.absence_start and absence_type==current.absence_type else None,requested_review_date=requested_review,answers=answers,
                ssow_version=SSOW,privacy_notice_version=config.privacy_notice_version,
                submitted_by_owner=access.actor(),accuracy_state="waiting")
            add_note(row,request.form.get("note"),access.actor())
            db.session.add(row);db.session.commit()
            flash("Submission saved. Staff member must confirm accuracy before review; no return authorisation given.","success")
        except ValueError as exc:
            db.session.rollback();flash(str(exc),"error")
        return route_back()

    @app.post("/admin/staff/return-to-work/settings")
    @admin_required
    def admin_return_to_work_settings():
        owner(); access.check()
        config = policy()
        if request.form.get("action") == "disable":
            if config:
                config.enabled = False; db.session.commit()
            flash("New submissions paused. Existing records remain private.","success"); return route_back()
        try:
            raw = request.form.get("retention_days","")
            if not raw.isascii() or not raw.isdecimal() or len(raw)>4: raise ValueError("Enter a valid retention period.")
            retention = int(raw)
            notice = request.form.get("privacy_notice_version","").strip()
            if not 30 <= retention <= 3650 or not notice or len(notice)>100:
                raise ValueError("Enter your approved retention period (30–3650 days) and staff privacy notice reference.")
            if request.form.get("approved") != "yes":
                raise ValueError("Confirm SSOW adoption, privacy arrangements and reviewer access before enabling.")
        except ValueError as exc:
            flash(str(exc) or "Check the policy settings.","error"); return route_back()
        if not config:
            config = Policy(id=1); db.session.add(config)
        config.enabled=True; config.retention_days=retention; config.privacy_notice_version=notice; config.approved_at=now()
        db.session.commit(); flash("Workflow enabled for staff explicitly granted access.","success"); return route_back()

    @app.post("/admin/staff/return-to-work/<int:record_id>/arrangements")
    @admin_required
    def admin_return_to_work_arrangements(record_id):
        owner(); access.check()
        config=policy()
        if not config or not config.enabled: abort(403)
        row=db.get_or_404(Record,record_id)
        locked_staff(row.staff_id);db.session.refresh(row)
        current=latest(row.staff_id)
        if not current or current.id!=row.id or row.status not in ("pending","reported"):
            db.session.rollback();return "This record is no longer awaiting review.",409
        try:
            agreed=parsed_date("agreed_review_date",minimum=uk_today())
            absence=request.form.get("absence_log")
            if absence not in ABSENCE_LOG: raise ValueError("Select the Connecteam absence status.")
            notes=list(row.review_notes or [])
            if len(notes)>=100: raise ValueError("Review note history is full; contact the administrator.")
            row.agreed_review_date=agreed;row.absence_log=absence
            row.review_notes=notes+[{"text":f"Review scheduled for {agreed.strftime('%d/%m/%Y')}. Absence: {ABSENCE_LOG[absence]}. No return authorisation given.","author":access.actor(),"date":now().strftime("%d/%m/%Y %H:%M UTC")}]
            db.session.commit();flash("Review arrangements saved. This is not permission to return.","success")
        except ValueError as exc:
            db.session.rollback();flash(str(exc),"error")
        return route_back()

    @app.post("/admin/staff/return-to-work/<int:record_id>/review")
    @admin_required
    def admin_return_to_work_review(record_id):
        owner(); access.check()
        config=policy()
        if not config or not config.enabled: abort(403)
        row=db.get_or_404(Record,record_id)
        locked_staff(row.staff_id)
        db.session.refresh(row)
        current=latest(row.staff_id)
        if not current or current.id != row.id or row.status not in ("pending","reported"):
            db.session.rollback(); return "This record is no longer awaiting review.",409
        if row.submitted_by_owner and row.accuracy_state!="confirmed":
            db.session.rollback();return "The staff member must confirm this submission's accuracy before a review decision.",409
        try:
            result=request.form.get("outcome")
            if result not in ("green","amber","red"): raise ValueError("Choose a decision.")
            if request.form.get("review_confirmed")!="yes": raise ValueError("Confirm the private human review.")
            review=parsed_date("review_date",minimum=uk_today())
            checked=request.form.getlist("rams_checks")
            if len(checked)!=len(RAMS_CHECKS) or set(checked)!=set(RAMS_CHECKS):
                raise ValueError("Confirm each RAMS control has been considered before saving the decision. Unresolved risks mean no unsafe return.")
            answers=row.answers or {}
            assessed={key:request.form.get("duty_"+key) for key in DUTIES}
            if any(value not in DUTY_RESULTS for value in assessed.values()):
                raise ValueError("Record an assessment for each duty, including duties not applicable to the role.")
            evidence=request.form.get("evidence")
            venue=request.form.get("venue")
            if evidence not in EVIDENCE or venue not in VENUE: raise ValueError("Record evidence and venue control status.")
            if request.form.get("support_discussed")!="yes": raise ValueError("Confirm that support and reasonable adjustments were discussed.")
            controls=request.form.getlist("controls")
            if len(controls)!=len(set(controls)) or set(controls)-CONTROLS.keys(): raise ValueError("Choose valid restrictions.")
            plan=request.form.get("duty_plan","").strip()
            if len(plan)>300: raise ValueError("Keep the operational plan within 300 characters.")
            if result in ("green","amber"):
                if (row.agreed_review_date or row.requested_review_date) and (row.agreed_review_date or row.requested_review_date) > uk_today():
                    raise ValueError("Review fitness on or after the agreed or requested review date before clearing duties.")
                if row.kind!="request" or answers.get("exclusion_clear")!="yes" or request.form.get("exclusion_checked")!="yes":
                    raise ValueError("Do not clear staff while infection exclusions or infection risks are unresolved.")
                if request.form.get("fitness_checked")!="yes": raise ValueError("Confirm that the proposed duties and travel are safe.")
                if "unresolved" in assessed.values() or "safe" not in assessed.values() or evidence=="outstanding" or venue=="unresolved":
                    raise ValueError("Do not approve duties with unresolved safety checks or outstanding required advice.")
                if venue=="before_event" and not plan:
                    raise ValueError("Record the outstanding venue checks and responsible person in the plan before approving.")
                if venue=="na" and any(assessed[k]=="safe" for k in ("painting","contact","handling","hygiene")):
                    raise ValueError("Venue checks cannot be marked not applicable for proposed in-person event duties.")
            if result=="green":
                if answers.get("normal_safe")!="yes" or answers.get("travel_safe")!="yes" or controls or "restricted" in assessed.values() or assessed["travel"]!="safe":
                    raise ValueError("Normal duties require confirmed normal fitness and safe travel with no restrictions.")
            if result=="amber":
                if answers.get("restricted_safe")!="yes" or not controls or not plan:
                    raise ValueError("Restricted duties require agreed safe tasks, selected controls and a duty plan.")
                if answers.get("travel_safe")!="yes" and set(controls)!={"remote"}:
                    raise ValueError("Travel fitness is uncertain. Agree remote-only work if appropriate, or remain off.")
                if "remote" in controls and (set(controls)!={"remote"} or assessed["admin"]!="safe" or any(assessed[k]=="safe" for k in DUTIES if k!="admin") or venue!="na"):
                    raise ValueError("Remote-only work requires safe administration, no on-site or travel duties, and no venue duties.")
                if "no_paint" in controls and assessed["painting"]=="safe": raise ValueError("Exclude painting in the task assessment when no painting is authorised.")
                if "no_lifting" in controls and assessed["handling"]=="safe": raise ValueError("Exclude handling in the task assessment when lifting and set-up are prohibited.")
            if result=="red" and controls:
                raise ValueError("Remain off is not a restricted-duty authorisation.")
            add_note(row,request.form.get("decision_note"),access.actor())
            row.status=result;row.reviewed_at=now();row.reviewed_by=access.actor()
            row.review_date=review;row.controls=controls or None;row.duty_plan=plan or None
            row.rams_checks=dict(RAMS_CHECKS);row.rams_reference=RAMS_REFERENCE
            row.assessment={"duties":[{"question":DUTIES[k],"result":DUTY_RESULTS[v]} for k,v in assessed.items()],
                "evidence":EVIDENCE[evidence],"venue":VENUE[venue],"venue_status":venue,"support_discussed":True}
            db.session.commit();flash("Private review decision saved.","success")
        except ValueError as exc:
            db.session.rollback();flash(str(exc),"error")
        return route_back()

    @app.post("/admin/staff/return-to-work/<int:record_id>/note")
    @admin_required
    def admin_return_to_work_note(record_id):
        owner();access.check()
        config=policy()
        if not config or not config.enabled: abort(403)
        row=db.get_or_404(Record,record_id)
        locked_staff(row.staff_id);db.session.refresh(row)
        current=latest(row.staff_id)
        if not current or current.id!=row.id:
            db.session.rollback();return "This record is no longer current. Refresh before adding a review note.",409
        note=request.form.get("note","").strip()
        entries=list(row.review_notes or [])
        if not note or len(note)>500 or len(entries)>=100:
            db.session.rollback();flash("Enter a work-related note of 1–500 characters. Each record supports up to 100 notes.","error");return route_back()
        row.review_notes=entries+[{"text":note,"author":access.actor(),"date":now().strftime("%d/%m/%Y %H:%M UTC")}]
        db.session.commit();flash("Review note saved privately. This does not change the return-to-work decision.","success")
        return route_back()

    @app.post("/admin/staff/return-to-work/<int:record_id>/remove")
    @admin_required
    def admin_return_to_work_remove(record_id):
        owner();access.check()
        config=policy()
        if not config or request.form.get("confirm_remove") != "yes": abort(400)
        row=db.get_or_404(Record,record_id);staff=locked_staff(row.staff_id);db.session.refresh(row)
        current=latest(row.staff_id)
        cutoff=now()-timedelta(days=config.retention_days)
        if (row.reviewed_at or row.created_at)>cutoff:
            abort(400,"The configured retention review date has not been reached.")
        # Never remove a current open/active restriction or expose an older decision as current.
        if current.id==row.id and (row.status not in ("green","red") or (row.status=="red" and staff.enabled) or Record.query.filter_by(staff_id=staff.id).count()>1):
            abort(400,"Resolve the current record and clean up older records first.")
        db.session.delete(row);db.session.commit();flash("Record removed following retention review.","success")
        return route_back()
