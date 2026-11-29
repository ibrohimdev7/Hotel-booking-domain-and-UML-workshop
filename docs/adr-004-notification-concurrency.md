# ADR-004: Send confirmation emails from a bounded queue

- Status: accepted
- Date: 2026-11-29
- Supersedes: nothing. Extends ADR-003 (the booking rule in the database).

## Context

Sending the confirmation email inside the booking request made a booking of a few milliseconds
take a full second: 1.02 s for one booking, 30.3 s for thirty (`docs/queue-trace.md`). The guest
waits for a mail server for no reason: the room is already theirs the moment the reservation is
committed, and the email tells them something the 201 response has already told them.

Taking it out of the request needs somewhere to put it, and the obvious first answer - an
unbounded queue - trades a slow request for an unbounded memory leak. A burst of 30 bookings left
29 jobs in memory; a burst of 30,000 would leave about 30,000, and the process would die taking the
bookings with it.

## Decision

Send confirmations from a **bounded in-memory queue** drained by a background worker.

- The queue holds 10 jobs (`HOTEL_QUEUE_CAPACITY`) and there is 1 worker (`HOTEL_WORKERS`).
- When the queue is full a job is **refused and counted**, not waited for. The booking still
  succeeds: a confirmation is not a booking.
- Four counters are published on `GET /stats`: accepted, rejected, completed and queued, with the
  invariant `accepted = completed + queued` once nothing is in flight.
- Stopping the app drains the queue before the worker stops.

The concurrency model is **one bounded queue with a worker**: the request causes this work but
does not own it, it has one stage, and it needs a limit. It still cannot survive the process being
killed.

## Alternatives considered

**No queue: keep sending inside the request.** Simplest, and already rejected by the measurement:
every guest waits a second for a mail server, and a mail server outage becomes a booking outage.

**An unbounded queue.** It has no answer to "what happens when the consumer is slower than the
producer for long enough": memory grows until the process dies. Rejected: a queue without a limit
means the limit is the machine, chosen by accident.

**An actor per room.** One mailbox per room, messages processed one at a time. Rejected: it would
serialise bookings per room and move the booking rule out of the database, which ADR-003 has just
decided against, and it is a much larger change than sending an email needs.

**A reactive pipeline.** Back-pressure is built into the protocol, and it composes well when there
are many stages. Rejected: this work has only one stage.

**Fork-join.** Rejected: fork-join splits one piece of work into parts and waits for all of them;
the email is not part of the booking and nobody waits for it.

**Structured concurrency.** The right default for work a request owns, because the task cannot
outlive the scope that started it. Rejected for exactly that reason: the email must outlive the
request.

**Software transactional memory.** Rejected: there is no shared state to compose; the queue is the
only shared thing and it is already thread-safe.

## Consequences

- A booking now answers in milliseconds (15 ms with a one-second sender) and no longer depends on
  the mail server being up.
- Under a burst, some guests get a room and no email: 19 of 30 in the bounded burst. That is now a
  counted, visible number (`notificationsRejected`) rather than a silent delay.
- The queue is in memory. A clean shutdown drains it; `kill -9` loses it, and nothing records what
  was lost.
- The counters are the monitoring. A rejected count that is not zero in normal running means the
  bound or the worker count is wrong.
- The booking and the confirmation now succeed and fail independently.

## When to revisit

- When a lost confirmation stops being acceptable. That is the transactional outbox, and P17
  builds it.
- When `notificationsRejected` is regularly above zero: the bound, the worker count or the sender
  is wrong, and `notificationsQueued` tells you which.
- When a second kind of background job appears, and a real job runner becomes cheaper than
  maintaining our own workers.
