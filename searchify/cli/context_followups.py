"""Known reference fragments use typed identity, not another model call."""

from searchify.cli import presentation as ui


def handle(request, memory):
    resolution = memory.conversation_context.resolution
    text = request.casefold().strip().rstrip(".!?")
    if memory.pending or memory.pending_review:
        return False  # The existing clarification owner must continue its goal.
    if resolution.kind == "folder" and resolution.folder:
        ui.report(
            "CURRENT FOLDER", summary=(("Folder", resolution.folder),), remember=False
        )
        memory.conversation_context.last_intent = "environment:cwd"
        memory.subject = "directory"
        return True
    if resolution.kind == "file" and text in ("that file", "this file"):
        path = resolution.paths[0]
        ref = next(
            (ref for ref in (*memory.files, *memory.review_files) if ref.path == path),
            None,
        )
        if ref:
            memory.selected_file = ref
        ui.report(
            "DISCUSSED FILE",
            summary=(("File", path),),
            next_step="Ask why it was suggested, show evidence, or check its cloud status.",
            remember=False,
        )
        return True
    return False
