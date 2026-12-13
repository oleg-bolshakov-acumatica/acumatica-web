from contextvars import ContextVar
from time import perf_counter


current = ContextVar("operation_metrics", default=None)


def add(name, value=1):
    sample = current.get()
    if sample is not None:
        sample[name] = sample.get(name, 0) + value


def elapsed(name, start):
    add(name, (perf_counter() - start) * 1000)
