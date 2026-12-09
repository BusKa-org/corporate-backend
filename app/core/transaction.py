from buska_core.transaction import transactional as core_transactional

from app.models.base import db


# Binds core's transactional() to this app's session so call sites stay `with transactional():`.
def transactional():
    return core_transactional(db.session)
