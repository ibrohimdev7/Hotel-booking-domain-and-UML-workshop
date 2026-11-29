# How far behind the replica runs

Measured with PostgreSQL 16, one primary and one replica on the same machine.

| Moment | replay_lag | bytes_behind |
| --- | --- | --- |
| Nothing happening | 0.6 ms | 0 |
| Straight after inserting 200 000 rows | 1.8 ms (old) | 32 116 176 |
| One second later | 0.6 ms | 2 120 |

Three bursts: one second later replay_lag was 0.6, 95 and 105 ms. In the first run it had
already dropped back to a small value, so the burst's own lag does not show in it.

Straight after the burst, replay_lag still showed the last quiet measurement:
it is the lag of the last change the replica confirmed, not of the change it
is still applying. bytes_behind is the honest number at that moment.

Right after a large write I would trust bytes_behind: it is the distance between the primary's
log and what the replica has applied right now, while replay_lag still describes an earlier change.

So a read sent to the replica within about 100 ms of a large write can miss
it, and a read within a millisecond or two of a single booking can too.

## When the replica stops

- Experiment 1, not waiting for the replica: with the replica stopped, GET /reservations/R101 answered 200 from the primary (Hotel-Read-From: primary), and booking nora-r7.json still answered 201 in 6.5 ms.
- Experiment 2, synchronous_commit = remote_apply: with the replica stopped, booking ali-r7.json got no answer in 10 s; it waited in COMMIT (SyncRep) with 0 bookings for Ali visible, and was saved (1) only when the replica came back, without the guest ever being told.
