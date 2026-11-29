# The interleaving that double-books R7

## What I ran

`tools/race_http.py` sends two `POST /reservations` for room R7, 2026-11-12 to
2026-11-14, at the same moment: one for Maya, one for Omar. The app ran with
`HOTEL_SLOW_STEP=1`.

```
Two bookings for R7, 2026-11-12 to 2026-11-14, sent at the same moment.

Maya -> 201 Created   {"id":"R105","status":"Confirmed","notificationFailed":false}
Omar -> 201 Created   {"id":"R106","status":"Confirmed","notificationFailed":false}

Confirmed reservations for R7 on 12-14 Nov: 2
DOUBLE BOOKED: the room has two confirmed reservations for the same nights.
```

## The interleaving, statement by statement

From the PostgreSQL statement log of that run.

| # | Maya's request | Omar's request | What the database holds |
|---|---|---|---|
| 1 | `BEGIN` | | no confirmed reservation for R7 on 12-14 Nov |
| 2 | `SELECT EXISTS (...)` -> false | | unchanged |
| 3 | | `BEGIN` | unchanged |
| 4 | | `SELECT EXISTS (...)` -> false | unchanged: Maya has inserted nothing yet |
| 5 | `nextval` -> 105, `INSERT R105` | | R105 exists, uncommitted and invisible to Omar |
| 6 | `COMMIT` | | R105 is now visible to everyone |
| 7 | | `nextval` -> 106, `INSERT R106` | nothing refuses it: no rule in the database forbids a second row |
| 8 | | `COMMIT` | R105 and R106 are both Confirmed for the same nights |

Both requests read "no clash", and both were telling the truth when they read
it. In my run Maya had even committed (row 6) before Omar inserted (row 7), and
it changed nothing: Omar's check had already run at row 4. The gap between the
check and the save is the whole bug: they are two separate statements, and
another transaction fits between them.

## Which anomaly this is

Write skew: both requests read the same set (the confirmed reservations that
overlap the stay), found it empty, and then each inserted a different row.
Repeatable Read does not stop it, because it only promises that a row you read
does not change under you, and no row either request read changed.

## The invariant this breaks

> A room never has two Confirmed reservations covering the same night.

## Why locking the reservation rows cannot fix it

`SELECT ... FOR UPDATE` on the overlapping reservations locks nothing, because at
the check there are no overlapping reservations to lock: you cannot lock a row
that does not exist yet.

## The four repairs, and what each one cost

| Repair | Did it stop the double booking? | What it cost, measured |
|---|---|---|
| In-process lock | With one instance, yes. With two, no. | Nothing, and it is worth nothing: with a second instance on port 5081 the race booked R107 and R108. |
| `SELECT ... FOR UPDATE` on a guard row | Yes | Omar waited **0.91 seconds** (905 ms) at his `FOR UPDATE` for a room he was never going to get. |
| Optimistic version checking | Yes | **Nobody waited**: the slowest statement took 0.8 ms. Maya's `UPDATE ... WHERE version = 0` matched 0 rows, so she rolled back, read again (version 1, overlap 1) and was refused: she did her work twice. |
| Exclusion constraint | Yes | One table only; the violation must be mapped to a readable 409; and it would not switch on until the double booking already in the table was cleaned up. |

A rule that several processes must obey has to live where all of them meet: in
the database.

## What it took to turn the constraint on

The table already held R107 and R108 from the two-instance race, and PostgreSQL
refused the constraint:

```
ERROR:  could not create exclusion constraint "reservations_no_overlap"
DETAIL:  Key (room, daterange(check_in, check_out, '[)'::text))=(R7, [2026-11-12,2026-11-14)) conflicts with key (room, daterange(check_in, check_out, '[)'::text))=(R7, [2026-11-12,2026-11-14)).
```

I cancelled R108 first, then the `ALTER TABLE` ran.

## What I kept

The exclusion constraint, with the pre-check left in front of it. It is the only
one of the four that no code path can forget: a direct `INSERT` in `psql` was
refused, and against two instances the race now gives one 201 and one 409.
