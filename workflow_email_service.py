"""Transactional event capture and paused-by-default custom workflow emails."""
from string import Formatter
from threading import Lock, Thread, Event
from flask import abort, has_request_context, jsonify, render_template, request, session, url_for
from secrets import compare_digest, token_urlsafe
from sqlalchemy import event as sa_event
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from email_delivery_queue import now
from workflow_rule_policy import GROUPS, match_run, message_key, validate_config
from workflow_sources import Resolver, event_specs

KIND='workflow_email'


def define_models(db):
    class EmailWorkflow(db.Model):
        id=db.Column(db.Integer,primary_key=True)
        title=db.Column(db.String(100),nullable=False)
        subject=db.Column(db.String(180),nullable=False)
        body=db.Column(db.Text,nullable=False)
        config=db.Column(db.JSON,nullable=False)
        enabled=db.Column(db.Boolean,nullable=False,default=False)
        archived=db.Column(db.Boolean,nullable=False,default=False)
        active_since=db.Column(db.DateTime)
        revision=db.Column(db.Integer,nullable=False,default=1)

    class EmailWorkflowEvent(db.Model):
        id=db.Column(db.Integer,primary_key=True)
        trigger=db.Column(db.String(32),nullable=False)
        source_id=db.Column(db.Integer,nullable=False)
        record_key=db.Column(db.String(64),nullable=False,index=True)
        record_id=db.Column(db.Integer,nullable=False)
        happened_at=db.Column(db.DateTime,nullable=False,index=True)
        processed=db.Column(db.Boolean,default=False,nullable=False,index=True)
        __table_args__=(db.UniqueConstraint('trigger','source_id',name='uq_workflow_event_source'),)

    class EmailWorkflowRun(db.Model):
        id=db.Column(db.Integer,primary_key=True)
        rule_id=db.Column(db.Integer,db.ForeignKey('email_workflow.id'),nullable=False)
        revision=db.Column(db.Integer,nullable=False)
        event_id=db.Column(db.Integer,db.ForeignKey('email_workflow_event.id'),nullable=False)
        key=db.Column(db.String(140),nullable=False)
        due_at=db.Column(db.DateTime,nullable=False,index=True)
        status=db.Column(db.String(12),nullable=False,default='waiting')
        reason=db.Column(db.String(220),nullable=False,default='')
        __table_args__=(db.UniqueConstraint('rule_id','revision','key',name='uq_email_workflow_run'),)

    class EmailWorkflowClaim(db.Model):
        key=db.Column(db.String(64),primary_key=True)
        run_id=db.Column(db.Integer,db.ForeignKey('email_workflow_run.id'),nullable=False)

    return EmailWorkflow,EmailWorkflowEvent,EmailWorkflowRun,EmailWorkflowClaim


def validated_text(payload):
    result={}
    for key,limit in [('title',100),('subject',180),('body',3000)]:
        value=payload.get(key)
        if not isinstance(value,str) or not 0<len(value.strip())<=limit:
            raise ValueError('Enter a valid '+key+'.')
        value=value.strip()
        if any(ord(ch)<32 and (key!='body' or ch not in '\r\n\t') for ch in value):
            raise ValueError('Remove unsupported characters from '+key+'.')
        if key!='title':
            for _,field,spec,conv in Formatter().parse(value):
                if field is not None and (field not in ('name','reference') or spec or conv):
                    raise ValueError('Use only {name} and {reference} as placeholders.')
        result[key]=value
    return result


def register(app,db,models,registry,settings,send,admin_required):
    Rule,Signal,Run,Claim=models
    queue=app.extensions['email_delivery_queue']
    resolver=Resolver(db,app,{**registry, 'BookingChange':app.extensions['portal_booking_change_model']})

    def capture(conn,event,identity,parent):
        if event not in GROUPS or not identity or not parent:
            return
        try:
            with conn.begin_nested():
                table=Rule.__table__
                enabled=conn.execute(db.select(table.c.config).where(table.c.enabled.is_(True),
                                                                     table.c.archived.is_(False))).scalars()
                if not any(event in data['triggers'] for data in enabled):
                    return
                conn.execute(Signal.__table__.insert().values(trigger=event,source_id=identity,record_id=parent,
                    record_key=f'{GROUPS[event]}:{parent}',happened_at=now(),processed=False))
        except IntegrityError:
            pass  # The same committed event cannot be recorded twice.
        except SQLAlchemyError:
            app.logger.exception('Could not capture workflow event %s',event)

    def emit(event,identity,parent=None):
        capture(db.session.connection(),event,identity,parent if parent is not None else identity)
    app.extensions['emit_workflow_event']=emit

    @sa_event.listens_for(db.session.session_factory,'before_flush')
    def collect(sql_session, _context, _instances):
        if has_request_context() and any(word in (request.endpoint or '') for word in ('import','restore','seed')):
            sql_session.info.pop('workflow_pending',None)
            return
        events=[]
        for is_new,items in ((True,sql_session.new),(False,sql_session.dirty)):
            for row in items:
                for kind,field in event_specs(row,is_new):
                    events.append((row,kind,field))
        sql_session.info['workflow_pending']=events

    @sa_event.listens_for(db.session.session_factory,'after_flush_postexec')
    def record(sql_session,_context):
        pending=sql_session.info.pop('workflow_pending',[])
        if not pending: return
        conn=sql_session.connection()
        for row,kind,field in pending:
            parent=getattr(row,field,None)
            capture(conn,kind,getattr(row,'id',None) or parent,parent)

    def stage_due():
        events=Signal.query.filter_by(processed=False).order_by(Signal.id).limit(100).with_for_update(skip_locked=True).all()
        for signal in events:
            rules=Rule.query.filter_by(enabled=True,archived=False).order_by(Rule.id).with_for_update().all()
            for rule in rules:
                if signal.trigger not in rule.config['triggers'] or not rule.active_since:
                    continue
                occurrences=[]
                if rule.config['logic']=='and':
                    occurrences=db.session.query(Signal.trigger,Signal.happened_at).filter(
                        Signal.record_key==signal.record_key,Signal.happened_at>=rule.active_since).all()
                matched=match_run(rule.config,signal.record_key,signal.trigger,signal.source_id,signal.happened_at,rule.active_since,occurrences)
                if not matched: continue
                key,due=matched
                if not Run.query.filter_by(rule_id=rule.id,revision=rule.revision,key=key).first():
                    db.session.add(Run(rule_id=rule.id,event_id=signal.id,revision=rule.revision,key=key,due_at=due))
            signal.processed=True
        db.session.flush()
        queued=db.select(queue.Job.target_id).where(queue.Job.kind==KIND)
        for run in Run.query.filter(Run.status=='waiting',Run.due_at<=now(),Run.id.notin_(queued)).order_by(Run.due_at).limit(100):
            queue.stage(KIND,run.id)

    def outcome(run,status,note):
        run.status=status;run.reason=note

    def deliver(target):
        run=db.session.get(Run,target)
        if not run or run.status in ('cancelled','skipped') or run.due_at>now():
            return None
        rule=Rule.query.filter_by(id=run.rule_id).with_for_update().one_or_none()
        if not rule or not rule.enabled or rule.archived or rule.revision!=run.revision:
            outcome(run,'cancelled','Rule paused, deleted or edited.');return None
        signal=db.session.get(Signal,run.event_id)
        signals=[signal]
        if rule.config['logic']=='and':
            related=Signal.query.filter(Signal.record_key==signal.record_key,
                Signal.trigger.in_(rule.config['triggers']),Signal.happened_at>=rule.active_since).order_by(Signal.happened_at,Signal.id)
            first={}
            for row in related: first.setdefault(row.trigger,row)
            signals=list(first.values())
            if {row.trigger for row in signals}!=set(rule.config['triggers']):
                outcome(run,'skipped','Not all required events happened.');return None
        recipients=[]
        for item in signals:
            recipient=resolver.resolve(item.trigger,item.source_id,item.record_id)
            if recipient is None or not recipient.email:
                outcome(run,'skipped','No eligible customer email or source record.');return None
            if recipient.cancelled:
                outcome(run,'cancelled','The booking was cancelled or declined.');return None
            if set(rule.config['checks'][item.trigger])-recipient.facts:
                reason='Deposit no longer outstanding.' if item.trigger=='deposit' else 'The required checks no longer pass.'
                outcome(run,'skipped',reason);return None
            recipients.append(recipient)
        if len({recipient.email.casefold() for recipient in recipients})!=1:
            outcome(run,'skipped','The events do not have the same recipient.');return None
        recipient=recipients[0]
        values=dict(name=recipient.name,reference=recipient.reference)
        subject,body=rule.subject.format_map(values),rule.body.format_map(values)
        if signal.trigger in ('sale','sale-refund') and any(word in subject.casefold() for word in ('receipt','payment confirmation')):
            outcome(run,'skipped','The till handles receipts separately.');return None
        alteration=next((item for item in signals if item.trigger=='booking-alteration'),None)
        record_key=signal.record_key
        if alteration:
            with app.test_request_context('/',base_url=settings()['public_app_url']):
                link=url_for('client.booking_detail',booking_id=alteration.record_id,_external=True,_anchor='booking-updates')
            body+=f'\n\nReview your booking updates: {link}'
            record_key=f'{record_key}/booking-alteration/{alteration.source_id}'
        identity=message_key(record_key,recipient.email,subject,body)
        claim=db.session.get(Claim,identity)
        if not claim:
            try:
                with db.session.begin_nested():
                    db.session.add(Claim(key=identity,run_id=run.id))
            except IntegrityError:
                claim=db.session.get(Claim,identity)
        if claim and claim.run_id!=run.id:
            outcome(run,'skipped','Matching message already claimed or sent for this record.');return None
        # Persist ownership before handing off to the provider. A worker crash
        # must not let another matching rule send through a different provider key.
        db.session.commit()
        db.session.refresh(rule)
        if not rule.enabled or rule.archived or rule.revision!=run.revision:
            outcome(run,'cancelled','Rule paused, deleted or edited.');return None
        accepted=bool(send(recipient.email,subject,body))
        outcome(run,'accepted' if accepted else 'failed',
                'Email provider accepted the message.' if accepted else 'Email provider did not confirm the message.')
        return accepted

    queue.handlers[KIND]=deliver
    queue.references[KIND]=lambda target:f'Workflow email #{target}'
    queue.recoveries.append(stage_due)
    app.extensions['workflow_email_service']={'stage':stage_due,'capture':emit}
    started=False
    lock=Lock()

    def work():
        tick=Event()
        while not tick.wait(30):
            with app.app_context():
                try:
                    with app.test_request_context('/',base_url=settings()['public_app_url']):
                        stage_due();queue.process(kind=KIND,recover=False)
                        staff_stage = app.extensions.get('staff_event_check_stage')
                        if staff_stage:
                            from staff_event_checks import KIND as STAFF_KIND
                            staff_stage()
                            queue.process(kind=STAFF_KIND, recover=False)
                except Exception:
                    db.session.rollback()
                    app.logger.exception('Workflow email delivery check failed')

    @app.before_request
    def start_workflow_worker():
        nonlocal started
        if not started and not app.testing and ':memory:' not in app.config['SQLALCHEMY_DATABASE_URI']:
            with lock:
                if not started:
                    Thread(target=work,daemon=True,name='workflow-email').start()
                    started=True

    def status_data(saved_id=None):
        rules=[dict(id=row.id,title=row.title,subject=row.subject,body=row.body,enabled=row.enabled,**row.config)
               for row in Rule.query.filter_by(archived=False).order_by(Rule.id.desc())]
        jobs=db.session.query(Run,Rule,Signal).join(Rule,Rule.id==Run.rule_id).join(Signal,Signal.id==Run.event_id)
        history=[dict(rule=rule.title,trigger=signal.trigger,due=run.due_at.isoformat()+'Z',status=run.status,reason=run.reason)
                 for run,rule,signal in jobs.order_by(Run.id.desc()).limit(50)]
        result=jsonify(rules=rules,history=history,saved_id=saved_id,csrf=session.setdefault('workflow_email_csrf',token_urlsafe(32)))
        result.headers['Cache-Control']='private, no-store'
        return result

    @app.get('/admin/communications/workflow-editor')
    @admin_required
    def workflow_email_page():
        return render_template('admin_workflow_email.html'), 200, {'Cache-Control':'private, no-store'}

    @app.route('/admin/communications/workflow-data',methods=['GET','POST'])
    @admin_required
    def workflow_email_data():
        if request.method=='GET': return status_data()
        value=session.get('workflow_email_csrf')
        if not value or not compare_digest(value,request.headers.get('X-Workflow-CSRF','')):
            abort(400)
        if request.content_length is None or request.content_length>24576: abort(413)
        data=request.get_json()
        if not isinstance(data,dict): abort(400)
        action=data.get('action')
        raw_id=data.get('id')
        rule=None
        if raw_id is not None:
            if type(raw_id) is not int or not 0<raw_id<2147483648: abort(400)
            rule=Rule.query.filter_by(id=raw_id,archived=action=='restore').with_for_update().first_or_404()
        if action=='save':
            try:
                if isinstance(data.get('wait'),str) and data['wait'].isdigit() and len(data['wait'])<8:
                    data['wait']=int(data['wait'])
                content=validated_text(data)
                config=validate_config(data)
            except ValueError as error:
                return jsonify(error=str(error)),400
            if not rule:
                if Rule.query.filter_by(archived=False).count()>=50:
                    return jsonify(error='Delete an unused workflow before creating another.'),400
                rule=Rule(**content,config=config,enabled=False)
                db.session.add(rule)
            else:
                rule.config=config
                for key,value in content.items(): setattr(rule,key,value)
                rule.revision+=1
                rule.active_since=now() if rule.enabled else None
        elif rule and action in ('enable','pause','delete','restore'):
            if action=='enable':
                if not rule.enabled: rule.active_since=now();rule.revision+=1
                rule.enabled=True
            else:
                rule.enabled=False
                rule.archived=action=='delete'
                if action=='restore': rule.active_since=None
        else: abort(400)
        if rule and rule.id is not None and action in ('save','pause','delete'):
            Run.query.filter(Run.rule_id==rule.id,Run.status.in_(('waiting','failed'))).update(
                {'status':'cancelled','reason':'Rule paused, deleted or edited.'},synchronize_session=False)
        db.session.commit()
        return status_data(rule.id if action=='save' else None)
