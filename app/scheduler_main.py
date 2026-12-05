"""Scheduler container entrypoint: runs the background jobs, without HTTP.

The API runs 4 gunicorn workers; if each started its own scheduler, the
notifications would go out duplicated. So the jobs live here, in a single
process, and the API workers start with RUN_SCHEDULER off.
"""

from buska_core.scheduler import run_scheduler_forever

from app import create_app

if __name__ == "__main__":
    run_scheduler_forever(create_app)
