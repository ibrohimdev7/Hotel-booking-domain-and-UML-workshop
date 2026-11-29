# The confirmation email, taken out of the request

## What the email was costing the guest

With `HOTEL_EMAIL_SECONDS=1` the request waited for the confirmation email before answering.
One booking (Maya, R7, 1-2 December):

```
POST /reservations -> 201 in 1.017864 s
{"id":"R113","status":"Confirmed","notificationFailed":false}
```

Thirty of them, one after another:

```
Sending 30 bookings, one after another...

Accepted: 30
Rejected: 0
Slowest booking: 1.03 s
Total: 30.3 s

GET /stats
{"searches":0,"databaseQueries":94,"cacheHits":0,"cacheMisses":0}
```

Thirty seconds to do a few milliseconds of booking work. Every guest waited a full second for a
room that was already theirs.

## With a queue in front of the sender

The booking writes the job onto a queue and answers. A background worker sends the email.
The same booking, with the same one-second sender:

```
POST /reservations -> 201 in 0.014871 s
{"searches":0,"databaseQueries":3,"cacheHits":0,"cacheMisses":0,"notificationsAccepted":1,"notificationsRejected":0,"notificationsCompleted":0,"notificationsQueued":0}
```

The email had not been sent when the guest got the answer: the worker had taken it off the queue
and was still sending it, so it was in neither completed nor queued. A second and a half later
`notificationsCompleted` was 1.

## Why an unbounded queue is not the answer

`HOTEL_QUEUE_CAPACITY=10000`:

```
Sending 30 bookings, one after another...

Accepted: 30
Rejected: 0
Slowest booking: 25 ms
Total: 0.2 s

GET /stats
{"searches":0,"databaseQueries":90,"cacheHits":0,"cacheMisses":0,"notificationsAccepted":30,"notificationsRejected":0,"notificationsCompleted":0,"notificationsQueued":29}
```

Accepted 30, rejected 0, queued 29: every guest was answered at once, and 29 emails were sitting
in memory waiting for a worker that sends one a second.

A burst of thirty thousand would have left about thirty thousand emails in memory with nothing
refusing them, until the process ran out of memory and took the bookings down with it.

## With a bound, and counted rejections

The queue holds 10. When it is full, a new job is refused and counted rather than waited for.

```
Sending 30 bookings, one after another...

Accepted: 30
Rejected: 0
Slowest booking: 36 ms
Total: 0.3 s

GET /stats
{"searches":0,"databaseQueries":90,"cacheHits":0,"cacheMisses":0,"notificationsAccepted":11,"notificationsRejected":19,"notificationsCompleted":0,"notificationsQueued":10}
```

All 30 bookings were accepted, 19 confirmations were refused on purpose, and queued never went
above 10. Accepted 11 + rejected 19 = 30.

```
GET /stats, eleven seconds later
{"searches":0,"databaseQueries":90,"cacheHits":0,"cacheMisses":0,"notificationsAccepted":11,"notificationsRejected":19,"notificationsCompleted":11,"notificationsQueued":0}
```

accepted 11 = completed 11 + queued 0. Everything the queue took, it finished.

Rejected above zero in normal running means the bound, the worker count or the sender is wrong,
and queued tells you which.

## What stopping the app does

A burst, then Ctrl+C in terminal 1 while the worker was still behind:

```
GET /stats right before Ctrl+C
{"searches":0,"databaseQueries":90,"cacheHits":0,"cacheMisses":0,"notificationsAccepted":11,"notificationsRejected":19,"notificationsCompleted":2,"notificationsQueued":8}

Draining the notification queue...
Notification worker stopped. NotificationCounts(accepted=11, rejected=19, completed=11, queued=0)
```

The app took 11.1 s to stop, because it sent the nine emails it still owed first.
accepted = completed and queued = 0: nobody was owed an email.

The same queued sender stopped without the drain (`close(drain=False)`), with 10 confirmations
accepted and 3 sent so far:

```
accepted=10  completed=4  queued=6
accepted == completed + queued: True
```

The counters still balance: the six confirmations are on the queue, counted as queued. They are
lost a moment later, when the process exits and the queue goes with it, and at that moment no
counter changes and nothing is logged.

## What this design still loses

The queue lives in memory. A polite stop (Ctrl+C or a normal deploy) drains it, but `kill -9`,
a crashed container or a power cut loses every email still on it, and nothing records which guests
were owed one. The fix is the transactional outbox: write the job into the database in the same
transaction as the booking, so the job and the reservation are saved or lost together. P17 builds it.
