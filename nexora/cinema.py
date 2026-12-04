"""Generate offline film specifications from the authorized page-indexed extracts."""

from .curriculum import fields, integer, sequence
from .policy import require


def storyboard(catalog, scenes, question_count):
    result = []
    elapsed = 0
    excerpts = catalog["excerpts"]
    for scene in sequence(scenes, 1, 16):
        fields(scene, "seconds narration visual animation checkpoint")
        seconds = integer(scene["seconds"], 1, 180)
        require(
            scene["animation"]
            in ("diagram", "number-line", "geometric-transform", "none"),
            "Unsupported animation",
        )
        narration = excerpts[integer(scene["narration"], 0, len(excerpts) - 1)]
        visual = excerpts[integer(scene["visual"], 0, len(excerpts) - 1)]
        result.append(
            {
                "start": elapsed,
                "end": elapsed + seconds,
                "narration": narration,
                "visual": visual,
                "animation": scene["animation"],
                "checkpoint": integer(scene["checkpoint"], 0, question_count - 1),
                "captions": narration["text"],
                "audio_description": visual["text"],
                "reduced_motion": True,
            }
        )
        elapsed += seconds
    return {
        "duration_seconds": elapsed,
        "language": catalog["language"],
        "scenes": result,
    }
