# Email workflow rollout

This release adds two forward-only revisions: 0004 (email rule tables) and 0005 (workflow definition, event, run and deduplication tables). It does not seed or enable a rule, change an existing automatic-email switch, or queue historic activity. The sample diagram test does not call the mail provider.

Before the live web service starts, run these using the deployment service's existing database configuration:

```sh
python -m flask --app app db-upgrade
python -m flask --app app db-check
```

Use the host's pre-deploy command for a supported web service with an external database. For SQLite on a persistent disk, run the upgrade from an environment that can see that disk. Do not point these commands at a new or temporary database when releasing to an existing portal.

After deploy, check the public booking page, then open Communications → Email configuration & automatic emails → Automated emails → Open the workflow editor. It should report no workflows until the owner adds one. Save an example paused, only use the dry-run button, and verify that no delivery is created. Do not enable a new rule as part of the rollout. Keep the existing delivery worker or scheduler using the same database.

If deployment needs to be rolled back, restore the previous web revision. The two new migrations are additive; leave their tables in place for investigation. Do not drop them during a rollback.
