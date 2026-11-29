"""The eight API tests: HTTP in, HTTP out, with the reservations in a list and the cache in a
dictionary. The two P09 tests are the last two: they are about what happens when two bookings for
the same room and the same nights are made at the same moment.

The list store keeps the same promise PostgreSQL's exclusion constraint keeps - save raises
OverlapRejected rather than double-booking a room - so these tests need neither Docker nor a
database, and they still test the rule the constraint protects.
"""
from __future__ import annotations

import threading
import unittest
from datetime import date

from fastapi.testclient import TestClient

from hotel_booking.api import CountingReservationStore, Stats, create_app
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
