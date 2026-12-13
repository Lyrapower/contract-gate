# Idempotent, but status() guesses "done" instead of looking.
def submit(target, action_id, args):
    return target.charge(args, idem_key=action_id)

def status(target, action_id):
    return "done"
