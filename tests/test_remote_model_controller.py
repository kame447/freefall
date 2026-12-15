from io import StringIO
import json
import unittest

from freefall.providers.remote_model_controller import Controller, Occupancy, Service
from freefall.providers.remote_model_helper import serve


class Lab:
    def __init__(self, owner="freefall"):
        self.service = Service("gen-a", owner, True)
        self.load = Occupancy.IDLE
        self.requests = []
        self.race = False

    def inspect(self):
        return self.service

    def occupancy(self, generation):
        return self.load

    def stop_if_same_owner_and_idle(self, generation, owner):
        self.requests.append((generation, owner))
        if self.race:
            self.load = Occupancy.ACTIVE
        if (self.service.generation, self.service.owner, self.load) != (generation, owner, Occupancy.IDLE):
            return False
        self.service = None
        return True


def release(controller, lease):
    controller.release(lease.generation, lease.token, borrowed=lease.borrowed)


class OwnershipTest(unittest.TestCase):
    def setup(self, owner="freefall"):
        lab = Lab(owner=owner)
        return lab, Controller(lab, provisioned_owner="freefall")

    def test_borrowed_eof_protocol_never_calls_stop_or_arm(self):
        for owner in ("orrery", None):
            lab, ctl = self.setup(owner)
            out = StringIO()
            self.assertEqual(serve(ctl, StringIO("arbitrary text"), out), 0)
            self.assertEqual(json.loads(out.getvalue()), {"status": "ready", "ownership": "borrowed"})
            ctl.retry_pending()
            self.assertEqual(lab.requests, [])
            self.assertIsNotNone(lab.service)

    def test_last_managed_release_can_stop_exact_owner(self):
        lab, ctl = self.setup()
        a, b = ctl.acquire(), ctl.acquire()
        release(ctl, a)
        self.assertEqual(lab.requests, [])
        release(ctl, b)
        self.assertEqual(lab.requests, [("gen-a", "freefall")])
        self.assertIsNone(lab.service)

    def test_unknown_and_active_prevent_stop(self):
        lab, ctl = self.setup()
        lease = ctl.acquire()
        lab.load = Occupancy.UNKNOWN
        release(ctl, lease)
        lab.load = Occupancy.ACTIVE
        ctl.retry_pending()
        self.assertEqual(lab.requests, [])
        lab.load = Occupancy.IDLE
        ctl.retry_pending()
        self.assertIsNone(lab.service)

    def test_leases_bind_token_generation_and_mode(self):
        lab, ctl = self.setup()
        lease = ctl.acquire()
        ctl.release("old", lease.token, borrowed=False)
        ctl.release(lease.generation, lease.token, borrowed=True)
        ctl.release(lease.generation, "another-token", borrowed=False)
        self.assertEqual(lab.requests, [])
        release(ctl, lease)
        release(ctl, lease)
        self.assertEqual(lab.requests, [("gen-a", "freefall")])

    def test_replaced_service_and_changed_owner_are_not_stopped(self):
        for new in (Service("gen-b", "freefall", True), Service("gen-a", "orrery", True)):
            lab, ctl = self.setup()
            lease = ctl.acquire()
            lab.service = new
            release(ctl, lease)
            self.assertEqual(lab.requests, [])
            self.assertEqual(lab.service, new)

    def test_atomic_adapter_refuses_new_external_work(self):
        lab, ctl = self.setup()
        lease = ctl.acquire()
        lab.race = True
        release(ctl, lease)
        self.assertIsNotNone(lab.service)
        self.assertEqual(lab.load, Occupancy.ACTIVE)

    def test_unhealthy_does_not_offer_ready(self):
        lab, ctl = self.setup()
        lab.service = Service("gen-a", "freefall", False)
        out = StringIO()
        self.assertEqual(serve(ctl, StringIO(), out), 1)
        self.assertEqual(json.loads(out.getvalue()), {"status": "failed", "reason": "unavailable"})
        self.assertEqual(lab.requests, [])
