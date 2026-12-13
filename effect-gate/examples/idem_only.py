# Idempotency key, no way to tell what happened when every attempt fails.
def submit(target, action_id, args):
    return target.charge(args, idem_key=action_id)
