"""Bounded synthetic source used for a fade from music to silence."""
from array import array


class Silence:
    error = None

    def __init__(self, frames):
        self.remaining = frames * 2

    @property
    def exhausted(self):
        return self.remaining <= 0

    def read(self, count):
        count = min(count, self.remaining)
        self.remaining -= count
        return array('f', [0]) * count

    def close(self):
        self.remaining = 0
