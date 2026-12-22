# 0009 — Two independent stops before the AWS credits run out

- **Status:** accepted, 2026-12-22. James: "We need a belts and suspenders way
  of ensuring we don't go over our credit limit", plus a warning when the
  forecast says the credits will not last 6 months. Both stops are live since
  2026-12-22.
- **Reversibility:** stop the timer; delete the `tuna-os-credit-stop` stack.
- **Related:** [0004-runs-on-rollout.md](0004-runs-on-rollout.md),
  [../aws-setup-commands.md](../aws-setup-commands.md)

## Why

Until now nothing stopped spending. The AWS budgets and RunsOn's daily budget
only send mail, and the machine quotas allow up to about $177 a day. The
credits are one single amount, valid for a year, not a monthly grant. When
they are gone the card on the account pays.

## Decision

| | Stop 1: spend guard | Stop 2: AWS credit stop |
|---|---|---|
| Runs on | karnataka, every 10 minutes | AWS Budgets |
| Learns of spend from | live machines listed by GitHub | the AWS bill, before credits |
| Delay | about 10 minutes | up to a day |
| Counts | machines, plus a fixed amount a day for the rest | everything |
| Acts at | 85% of the credits, or 3 days before they expire | 90% of the credits |
| Action | deletes the variables that send jobs to AWS; jobs go back to GitHub-hosted runners | forbids RunsOn to start machines |
| Blind to | a wrong price; jobs started by hand with `runs-on` | the last day; the expiry date |

They share no credentials, no data and no host, so one fault cannot disable
both. The 10% left after stop 2 is there for AWS's delay and for machines
already running, which RunsOn ends after 12 hours at most.

**Warning.** Once a day, stop 1 sends a phone alert if the average of the last
7 days would reach the stop level before 2027-06-22. The alert says what daily
amount would last. It does not slow anything down.

**Monthly forecast.** The guard also adds this month's spend to the recent pace
times the days left. If that is over `monthly_budget_usd` it sends an alert, at
most every 3 days, and once the month is really over, at most every 7 days.
These alerts turn nothing off: only the credit total does. The budget starts
at $1,300, the month-one plan ($900 for builds, $400 for Kiro). AWS sends its
own forecast mail for the same amount, but on 2026-12-22 it forecast $0.12:
it has almost no history to work from yet.

**Broken guard.** Three checks in a row that cannot read a repository, a
missing total or a broken config also send an alert. The guard never starts
again from zero by itself. If karnataka is off, the gap is charged at the
usual pace when it comes back; meanwhile only stop 2 protects.

## Limits to know

- After stop 2, jobs that ask for AWS wait instead of moving. Stop 1 comes
  first so that this should not happen.
- Prices in the guard are estimates, set a little above what jobs reported. An
  automatic retry on on-demand costs about twice as much and looks the same.
  Correct the total to the AWS bill every week or so:
  `aws-spend-guard.py --set-spent <USD before credits>`.
- The credits pay for Kiro too: on 2026-12-22 they covered the whole bill.
- If the RunsOn stack is ever made again, its role gets a new name. Deploy the
  credit stop again with it, or stop 2 protects nothing.
- `tuna-os-charged-to-card` still mails when the card pays more than $1.

## Checked on 2026-12-22

- Stop 1: deleted and restored a throwaway variable in this repository.
- Stop 2, with the IAM policy simulator: with the policy attached, starting
  machines is denied and stopping them is allowed. The budget's role may attach
  this policy to the RunsOn role and no other. RunsOn has one role that starts
  machines, `RunsOnServiceRole`. AWS firing the action by itself has not been
  seen: that needs the budget to be reached.

## Use

```sh
aws-spend-guard.py --status    # spent, pace, date it would stop
aws-spend-guard.py --resume    # put the variables back after a stop
systemctl --user list-timers aws-spend-guard.timer
```

Setup is in [../aws-setup-commands.md](../aws-setup-commands.md#credit-stop).
