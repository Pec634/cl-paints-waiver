from datetime import datetime
import unittest

from workflow_rule_policy import match_run, message_key, scheduled_at, validate_config


class WorkflowRulePolicyTests(unittest.TestCase):
    def test_and_is_on_one_record_and_uses_last_event(self):
        config = validate_config(dict(triggers=['order','order-paid'], logic='and',wait=3,unit='days'))
        placed = datetime(2027,3,24,10)
        paid = datetime(2027,3,26,10)
        self.assertIsNone(match_run(config,'order:1','order-paid',4,paid,placed,[('order-paid',paid)]))
        self.assertIsNone(match_run(config,'order:1','order-paid',4,paid,paid,[('order',placed),('order-paid',paid)]))
        self.assertEqual(match_run(config,'order:1','order-paid',4,paid,placed,[('order',placed),('order-paid',paid)]),
                         ('order:1', datetime(2027,3,29,9)))

    def test_or_separate_sources_and_no_backfill(self):
        config = validate_config(dict(triggers=['website','portal'],logic='or',wait=0,unit='days'))
        now = datetime(2027,1,1)
        self.assertIsNone(match_run(config,'website:1','website',1,datetime(2026,12,31),now,[]))
        self.assertEqual(match_run(config,'website:1','website',1,now,now,[]),('website:1/website/1',now))
        self.assertEqual(match_run(config,'portal:1','portal',1,now,now,[]),('portal:1/portal/1',now))

    def test_mandatory_checks_and_invalid_rules(self):
        config = validate_config(dict(triggers=['deposit'],logic='when',checks={'deposit':[]},wait=2,unit='weeks'))
        self.assertEqual(config['checks']['deposit'],['open','unpaid'])
        for values in (
            dict(triggers=['sale','website'],logic='and'),
            dict(triggers=['date-accepted','date-declined'],logic='and'),
            dict(triggers=['sale','sale'],logic='or'),
            dict(triggers=['sale'],logic='when',checks={'sale':['do_not_check']}),
            dict(triggers=['sale'],logic='when',wait=13,unit='months'),
        ):
            with self.assertRaises(ValueError):
                validate_config(dict(wait=1,unit='days') | values)

    def test_calendar_delays(self):
        self.assertEqual(scheduled_at(datetime(2027,1,31,10),1,'months'),datetime(2027,2,28,10))
        self.assertEqual(scheduled_at(datetime(2027,3,26,10),1,'weeks'),datetime(2027,4,2,9))
        self.assertEqual(scheduled_at(datetime(2027,3,28,0,30),1,'hours'),datetime(2027,3,28,1,30))

    def test_duplicate_keys_are_record_and_recipient_specific(self):
        base = message_key('booking:4','Owner@example.test',' Hello  there','A message')
        self.assertEqual(base,message_key('booking:4','owner@example.test','hello there','a message'))
        self.assertNotEqual(base,message_key('booking:5','owner@example.test','hello there','a message'))
        self.assertNotEqual(base,message_key('booking:4','other@example.test','hello there','a message'))
