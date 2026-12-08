# HTTP test handlers: http.server dispatches by HTTP method and calls the logging hook.
_.do_GET
_.do_HEAD
_.log_message

# SkillStatus is serialized with dataclasses.asdict for the drift command's JSON output.
_.pinned_ref

# The tarfile test fixture sets TarInfo.size for tarfile.addfile to read.
_.size
