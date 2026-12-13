# Idempotency key + reconciliation through a read-only lookup.
def submit(target, action_id, args):
    return target.charge(args, idem_key=action_id)

def status(target, action_id):
    return "done" if target.find(action_id) is not None else "not_done"
