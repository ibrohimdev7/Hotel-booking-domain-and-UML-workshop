"""The eleven API tests: HTTP in, HTTP out, with the reservations in a list and the cache in a
dictionary. The two P09 tests are the last two: they are about what happens when two bookings for
the same room and the same nights are made at the same moment.

The list store keeps the same promise PostgreSQL's exclusion constraint keeps - save raises
OverlapRejected rather than double-booking a room - so these tests need neither Docker nor a
database, and they still test the rule the constraint protects.
"""
from __future__ import annotations

import threading
import time
import unittest
from datetime import date

from fastapi.testclient import TestClient

from hotel_booking.api import CountingReservationStore, Stats, create_app
from hotel_booking.notifications import Confirmation
from hotel_booking.notifications.internal import EmailNotificationSender, QueuedNotificationSender
from hotel_booking.api_cache import AvailabilityCache
from hotel_booking.reservations import BookingService, DateRange, Guest, OverlapRejected, Reservation
from hotel_booking.reservations.internal import InMemoryReservationStore
from hotel_booking.rooms import Room

R7 = Room("R7", "Standard")
R8 = Room("R8", "Deluxe")
MAYA = {"guestName": "Maya", "guestEmail": "maya@example.com", "room": "R7",
        "checkIn": "2026-11-12", "checkOut": "2026-11-14"}
OMAR = {**MAYA, "guestName": "Omar", "guestEmail": "omar@example.com"}


class InMemoryKeyValueStore:
    """The three Redis commands, in a dictionary. No TTL: a test is over in milliseconds."""

    def __init__(self) -> None:
        self._values: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self._values.get(key)

    def set(self, key: str, value: str, ttl_seconds: int) -> None:
        self._values[key] = value

    def increment(self, key: str) -> None:
        self._values[key] = str(int(self._values.get(key, "0")) + 1)


class SilentNotificationSender:
    def __init__(self) -> None:
        self.sent = 0

    def send_confirmation(self, confirmation) -> None:
        self.sent += 1


def new_app(slow_step_seconds: float = 0):
    """One app over one list store, so a test can look at the store afterwards."""
    store = InMemoryReservationStore()
    stats = Stats()
    rooms = [R7, R8]

    from contextlib import contextmanager

    @contextmanager
    def unit_of_work():
        yield BookingService(rooms, CountingReservationStore(store, stats), SilentNotificationSender(),
                             slow_step_seconds=slow_step_seconds)

    app = create_app(rooms, unit_of_work, stats, AvailabilityCache(InMemoryKeyValueStore()))
    return app, store


def new_client() -> TestClient:
    return TestClient(new_app()[0])


class ApiTests(unittest.TestCase):
    def test_a_free_room_can_be_searched_and_booked(self) -> None:
        client = new_client()
        first = client.post("/reservations", json=MAYA)
        self.assertEqual(201, first.status_code)
        self.assertEqual("R101", first.json()["id"])

    def test_the_same_room_cannot_be_booked_twice(self) -> None:
        client = new_client()
        client.post("/reservations", json=MAYA)
        second = client.post("/reservations", json=OMAR)
        self.assertEqual(409, second.status_code)
        self.assertEqual("Unavailable", second.json()["title"])

    def test_a_stay_that_ends_before_it_starts_is_refused(self) -> None:
        response = new_client().post("/reservations", json={**OMAR, "room": "R8",
                                                            "checkIn": "2026-11-15", "checkOut": "2026-11-15"})
        self.assertEqual(400, response.status_code)

    def test_a_reservation_can_be_cancelled_once(self) -> None:
        client = new_client()
        client.post("/reservations", json=MAYA)
        self.assertEqual(204, client.delete("/reservations/R101").status_code)
        second = client.delete("/reservations/R101")
        self.assertEqual(404, second.status_code)

    def test_the_second_search_is_answered_by_the_cache(self) -> None:
        client = new_client()
        client.get("/rooms/availability?checkIn=2026-11-12&checkOut=2026-11-14")
        client.get("/rooms/availability?checkIn=2026-11-12&checkOut=2026-11-14")
        stats = client.get("/stats").json()
        self.assertEqual(1, stats["cacheMisses"])
        self.assertEqual(1, stats["cacheHits"])

    def test_a_booking_and_a_cancel_make_the_next_search_fresh(self) -> None:
        client = new_client()
        client.get("/rooms/availability?checkIn=2026-11-12&checkOut=2026-11-14")
        client.post("/reservations", json=MAYA)
        after_booking = client.get("/rooms/availability?checkIn=2026-11-12&checkOut=2026-11-14").json()
        self.assertEqual(["R8"], [room["number"] for room in after_booking["rooms"]])
        client.delete("/reservations/R101")
        after_cancel = client.get("/rooms/availability?checkIn=2026-11-12&checkOut=2026-11-14").json()
        self.assertEqual(["R7", "R8"], [room["number"] for room in after_cancel["rooms"]])

    # ---------------------------------------------------------------- P09
    def test_two_bookings_at_the_same_moment_give_the_room_one_reservation(self) -> None:
        """Step 1's race, as a test. Both requests pass the pre-check; only one may be saved."""
        app, store = new_app(slow_step_seconds=0.3)  # wide enough that both pass the check first
        client = TestClient(app)
        answers: dict[str, int] = {}

        maya = threading.Thread(target=lambda: answers.update(maya=client.post("/reservations", json=MAYA).status_code))
        omar = threading.Thread(target=lambda: answers.update(omar=client.post("/reservations", json=OMAR).status_code))
        maya.start()
        omar.start()
        maya.join()
        omar.join()

        self.assertEqual([201, 409], sorted(answers.values()))
        stay = DateRange(date(2026, 11, 12), date(2026, 11, 14))
        self.assertEqual(1, store.count_confirmed(R7, stay))

    def test_the_store_refuses_an_overlapping_save_even_without_the_pre_check(self) -> None:
        """The promise the exclusion constraint keeps in PostgreSQL, kept by the list store too.
        Nothing calls has_overlap here: save itself must refuse."""
        store = InMemoryReservationStore()
        stay = DateRange(date(2026, 11, 12), date(2026, 11, 14))
        store.save(Reservation("R101", Guest("Maya", "maya@example.com"), R7, stay))

        overlapping = Reservation("R102", Guest("Omar", "omar@example.com"), R7,
                                  DateRange(date(2026, 11, 13), date(2026, 11, 15)))
        with self.assertRaises(OverlapRejected):
            store.save(overlapping)
        self.assertEqual(1, store.count_confirmed(R7, stay))


if __name__ == "__main__":
    unittest.main()


class NotificationQueueTests(unittest.TestCase):
    """P10: what the bounded queue promises, refuses and finishes."""

    @staticmethod
    def _confirmation(number: int) -> Confirmation:
        return Confirmation(f"R{number}", f"g{number}@example.com", "R7",
                            date(2026, 12, 1), date(2026, 12, 2))

    def test_a_booking_does_not_wait_for_a_slow_confirmation(self):
        """The whole point of the queue: a one-second email must not cost the guest a second."""
        slow = EmailNotificationSender(send_seconds=1)
        notifications = QueuedNotificationSender(slow, capacity=10, workers=1)
        self.addCleanup(notifications.close, False)

        started = time.monotonic()
        notifications.send_confirmation(self._confirmation(1))
        handed_over = time.monotonic() - started

        self.assertLess(handed_over, 0.1, "handing the email to the queue must be immediate")
        self.assertEqual(0, slow.sent, "and the email has not been sent yet")
        self.assertEqual(1, notifications.counts().accepted)

    def test_a_burst_larger_than_the_bound_is_refused_and_counted(self):
        """Thirty confirmations into a queue of ten.

        The exact split depends on whether the worker got a turn during the burst, which differs
        between runtimes and between runs, so what is asserted here is what the bound actually
        promises rather than a number."""
        notifications = QueuedNotificationSender(EmailNotificationSender(send_seconds=1),
                                                 capacity=10, workers=1)
        self.addCleanup(notifications.close, False)

        for number in range(30):
            notifications.send_confirmation(self._confirmation(number))

        counts = notifications.counts()
        self.assertEqual(30, counts.accepted + counts.rejected, "every confirmation is accounted for")
        self.assertLessEqual(counts.queued, 10, "the queue never grows past its bound")
        self.assertGreater(counts.rejected, 0, "and the bound really did refuse some")
        # Not an equality: a worker may be part-way through sending one job, so it is neither
        # queued nor completed yet. At most one per worker can be in flight.
        in_flight = counts.accepted - counts.completed - counts.queued
        self.assertGreaterEqual(in_flight, 0)
        self.assertLessEqual(in_flight, 1, "at most one job per worker can be in flight")

    def test_a_drained_shutdown_finishes_everything_it_accepted(self):
        """accepted == completed and nothing left queued, which is what "owes nobody an email" means."""
        slow = EmailNotificationSender(send_seconds=0.02)
        notifications = QueuedNotificationSender(slow, capacity=10, workers=1)
        for number in range(10):
            notifications.send_confirmation(self._confirmation(number))

        notifications.close(drain=True)

        counts = notifications.counts()
        self.assertEqual(10, counts.accepted)
        self.assertEqual(10, counts.completed)
        self.assertEqual(0, counts.queued)
        self.assertEqual(10, slow.sent)
