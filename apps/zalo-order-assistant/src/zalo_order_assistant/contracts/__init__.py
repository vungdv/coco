"""The shapes that cross a boundary inside the Assistant (ADR-0021): the events the channels produce and the statuses
an input ends with. Producers and consumers import these modules, not each other. Data only, no I/O.

This file imports nothing: the event shapes import the queue's `CloudEvent`, and the queue imports no contract."""
