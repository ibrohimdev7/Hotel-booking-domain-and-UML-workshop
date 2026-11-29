# P03 design notes

## Why design before code

Low-level design decides how classes are created inside a program, what each class does, what data it stores, and how classes work together.

## Where the methods live

- `Cancel()` lives in `Reservation`, because cancelling changes that reservation's own status.
- `HasOverlap(room, stay)` lives in `ReservationStore`, because the store can see all reservations and check whether another confirmed booking already uses the room on those nights.

## Activity traces

Omar asks for R7 on 13–15 November, while Maya has 12–14. First diamond: is check-out after check-in? Yes. Second diamond: does a Confirmed booking share a night? Yes, the 13th. The request ends at “Unavailable · save nothing”.

Nora asks for R7 on 14–16 November, while Maya has 12–14. First diamond: is check-out after check-in? Yes. Second diamond: does a Confirmed booking share a night? No, Maya has the nights of the 12th and 13th and Nora needs the 14th and 15th. The request goes through “Save the reservation as Confirmed” and “Send the confirmation email” and ends at “Accepted + reservation id” (R102).

Omar asks for R8 on 15–15 November. First diamond: is check-out after check-in? No, check-out is the same day as check-in, so there is no night at all. The request ends at “InvalidDates · save nothing”; the second diamond is never reached.

## Prediction

I expect Nora's line to be “Accepted R102”. Her nights (14th and 15th) do not share a night with Maya's (12th and 13th), and Omar's request was refused, so only R101 is saved before her and the next id is R102.

## The race

Prediction: R7 will have 2 Confirmed reservations for 12–14 November, because both requests can check the store before either one saves.

What happened: both Maya's and Omar's requests asked the store while it was still empty, both got “false” and both saved, so R7 now has two Confirmed bookings for the same nights and R3 is broken. The problem appears in `Reserve` between `store.HasOverlap(room, stay)` (the check) and `store.Save(reservation)` (the act): during that gap the other request checks too and acts on an answer that is already out of date.

# P04 design notes

## Refactoring

A refactoring changes how the code is organised (names, files, which class depends on which) but must not change what the app answers to any request.

Must stay the same:

- The tests from Step 2: all 6 still pass after every move.
- The demo output: the same nine lines as in P03.
- The race demo: still “Double booking!”, because refactoring does not fix bugs.

## What our code breaks

- BookingService asks for exactly ReservationStore (D: dependency inversion).
  In P07 we would have to edit BookingService just to use a database.
- BookingService asks for exactly EmailSender (D and O: dependency inversion, open/closed).
  To send SMS we would have to open BookingService and change its constructor and Reserve(), and in the tests we cannot plug in a sender that fails, so we cannot prove that a failed email keeps the booking.

## Proof

- Tests: `python -m unittest -v` → 6 of 6 passed after the refactoring, and no test body changed (only the import and `new_service()`).
- Demo: `python main.py` → the same nine lines as P03 (checked line by line with `diff` against the P03 output).
- Race: `python main.py --race` → still double-booked: Maya Accepted R101, Omar Accepted R102, 2 Confirmed reservations for R7.

# P06 design notes

## Before

- Tests: 8 passed (`python -m unittest -v`).
- Demo: the nine lines from P04 (`python main.py`).
- Race: still double-booking: Maya Accepted R101, Omar Accepted R102 (`python main.py --race`).

## Modules

| Module | Public contract (others may use) | Internal code (only the module, the wiring and the tests) |
|---|---|---|
| Rooms | Room, the room catalog promise | InMemoryRoomCatalog |
| Reservations | BookingService, BookingResult, Reservation, DateRange, Guest, ReservationStatus, the store promise | InMemoryReservationStore |
| Payments | PaymentStatus, the payment service promise | SimulatedPaymentService |
| Notifications | Confirmation, the notification sender promise | EmailNotificationSender, SmsNotificationSender |

## Architecture rules

1. Reservations uses only the public contracts of other modules: BookingService may use the Notifications contract, never the email sender.
2. Rooms does not depend on any other module: Rooms knows nothing about reservations, money or messages.
3. Payments and Notifications do not depend on Reservations: the arrows point one way, from Reservations outwards.

## Broken on purpose

Rule 1 “Reservations uses only the public contracts of other modules” failed (Contracts: 2 kept, 1 broken); the message named hotel_booking.reservations.booking -> hotel_booking.notifications.internal (l.8), the line that imported EmailNotificationSender.

## After

- Tests: 8 passed (`python -m unittest -v`), and `lint-imports`: 3 kept, 0 broken.
- Demo: the same nine lines as in Before (`python main.py`).
- Race: still double-booking: Maya Accepted R101, Omar Accepted R102 (`python main.py --race`).

# P07 design notes

## API decisions

- The free rooms come in text order of the room number, so R10 comes before R7, and “after” compares the room numbers as text too.
- A client compares an error by its title (for example Unavailable); detail is only a sentence for people and may change.
- The room type is not a fixed list in the API: it is catalog data from the rooms table (Standard, Deluxe, …), so a new type needs no API change.

## API tests

- Search: GET /rooms/availability?checkIn=2026-11-12&checkOut=2026-11-14 → 200 with R7 and R8, "next": null.
- Book, then book again: POST Maya for R7 12–14 Nov → 201 {"id":"R101","status":"Confirmed","notificationFailed":false}; POST Omar for R7 13–15 Nov → 409 Unavailable.
- Wrong dates: POST with checkOut equal to checkIn (R8, 15–15 Nov) → 400 InvalidDates as application/problem+json.
- Cancel twice: POST Maya, then DELETE /reservations/R101 → 204, and again → 404 NotFound.

## After

- Checks: 15 green: 12 tests (8 behaviour + 4 API) and `lint-imports`: 3 kept, 0 broken.
- The seven answers: all seven requests in docs/api-check.md answered exactly as expected (✓ 1–7).
- Restart check: Maya's second booking R102 survived the restart; the search after it shows only R8, and the table has R101 Cancelled and R102 Confirmed.

# P08 design notes

## Cache rule

Booking never reads the cache: POST and DELETE always ask PostgreSQL, the source of truth.

## After

- Checks: 17 green: 14 tests (8 behaviour + 6 API) and `lint-imports`: 3 kept, 0 broken.
- Measurements: 1,000 searches for 12–14 Nov cost 2,000 database queries without the cache (p95 3.3 ms) and 2 with it (999 hits, p95 1.5 ms).
- Stale result: before invalidation a search right after Maya's booking still listed R7; after it, every booking and cancel raises availability:version and the next search shows only R8.

# P09 design notes

# P10 design notes

# P11 design notes

- Step 1 test: the same booking sent twice with Idempotency-Key k-7f3a must get 201 both times with the same body and leave one reservation; today the retry gets 409 Unavailable for Maya's own room.
- Step 4: a duplicate-key error (SQLSTATE 23505) on idempotency_keys now means "this request is a retry": nothing is booked, and the answer is read from the row stored under the key.

# P12 design notes

- Step 3: the refresh said 404 because it read the replica, whose replay was paused: R101 was committed on the primary but not yet applied on the replica.
