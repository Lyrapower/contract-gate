# No idempotency key: a retry after a lost response charges twice.
def submit(target, action_id, args):
    return target.charge(args)
