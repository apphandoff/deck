import json
import math

from pydantic import ValidationError

from ..models import DeckPlan
from ..providers.codex import MODEL
from ..store import digest, read, save

SLACK = 0.5
WINDOW_THRESHOLD = 40 * 60


def strict_schema(model):
    schema = model.model_json_schema()
    # Numeric and string constraints are enforced locally across model versions.
    supported = {"$defs", "$ref", "type", "title", "properties", "required", "additionalProperties", "enum",
                 "items", "anyOf", "description"}
    def subset(node):
        return {k: ({name: subset(item) for name, item in v.items()} if k in {"$defs", "properties"}
                    else subset(v) if k == "items" else [subset(item) for item in v] if k == "anyOf"
                    else v) for k, v in node.items() if k in supported}
    return subset(schema)


def validate_window(plan, cadence, start, end, first_index=1, final=True, continuity=True):
    frames = plan.frames
    if not frames:
        raise ValueError("frames must contain at least one frame")
    entities = {item.id for item in plan.entities}
    if len(entities) != len(plan.entities) or (entities and not continuity):
        raise ValueError("entity ids must be unique and only appear when continuity is enabled")
    errors = []
    previous = start
    for position, frame in enumerate(frames):
        last = position == len(frames) - 1
        stop = end if last else frame.end
        label = f"frame {first_index + position}"
        if frame.index != first_index + position:
            errors.append(f"{label}: received index {frame.index}")
        if abs(frame.start - previous) > SLACK:
            errors.append(f"{label}: start {frame.start:g} must meet previous end {previous:g}")
        if last and abs(frame.end - end) > SLACK:
            errors.append(f"{label}: end {frame.end:g} must match {end:g}")
        length = stop - previous
        if length <= 0 or length > cadence["max_sec"] + 0.001 or (
                not (final and last) and length < cadence["min_sec"] - 0.001):
            errors.append(f"{label}: snapped length {length:g}s is outside cadence")
        if set(frame.entity_ids) - entities or len(frame.entity_ids) != len(set(frame.entity_ids)):
            errors.append(f"{label}: entity_ids must be distinct and declared")
        frame.start, frame.end = previous, stop
        previous = stop
    if errors:
        raise ValueError("; ".join(errors[:16]))
    return plan


def narration_for(frames, segments):
    cursor = 0
    for frame in frames:
        while cursor < len(segments) and segments[cursor]["end"] <= frame.start:
            cursor += 1
        words = []
        for index in range(cursor, len(segments)):
            segment = segments[index]
            if segment["start"] >= frame.end:
                break
            if segment["end"] > frame.start:
                words.append(segment["text"])
        frame.spoken_text = " ".join(words)


async def plan_story(codex, session, transcript, folder):
    duration = session["duration"]
    genre = session["genre"]
    config, options = genre["config"], session["options"]
    cadence, segments = config["cadence"], transcript["segments"]
    key = digest(["deck-plan-v1", MODEL, genre["fingerprint"], options, transcript["key"], segments])
    result_path = folder / "plan.json"
    meta_path = folder / ".plan-state.json"
    meta = read(meta_path) or {}
    saved = read(result_path)
    if meta.get("key") == key and saved and meta.get("plan_hash") == digest(saved):
        return DeckPlan.model_validate(saved)
    chunks = 1 if duration <= WINDOW_THRESHOLD else math.ceil(duration / (34 * 60))
    locked, frames, title = {}, [], ""
    schema = strict_schema(DeckPlan)
    for index in range(chunks):
        start, end = duration * index / chunks, duration * (index + 1) / chunks
        active = [s for s in segments if s["end"] > start and s["start"] < end]
        carry = [frame.model_dump() for frame in frames[-3:]]
        prompt = (
            f"Plan an illustrated audio-to-video sequence for [{start:.6f}, {end:.6f}] seconds. "
            f"Begin indexing at {len(frames)+1}. Lock each cut to a real speech/concept boundary or subdivide a long "
            f"segment into meaningful phases. Cover the interval exactly, with no gaps. Cadence in seconds: {cadence}. "
            f"Only the final frame of the entire audio can be shorter than {cadence['min_sec']}. "
            "Use each beat's actual narration and any explicit carry-forward state as evidence, without invented facts. "
            "Fill image_prompt with the concrete scene, composition and any exact visible words allowed by the grammar. "
            "Keep spoken_text concise; the transcript will supply verbatim quotes. "
            f"Default transition: {options['transition'] or config['default_transition']}. "
            f"Text policy: {config['text_policy']}. Continuity: {config['continuity']}. "
            "If continuity is on, include canonical visual locks for recurring characters, locations and props. "
            "Repeat existing locks without modification, add locks only for newly recurring subjects, and declare each "
            "frame's matching entity_ids. If continuity is off return empty entities and entity_ids. "
            f"\n\nGENRE GRAMMAR\n{genre['grammar']}\n\nCREATIVE NOTE\n{options['custom_note']}"
            f"\n\nEXISTING LOCKS\n{json.dumps([e.model_dump() for e in locked.values()], ensure_ascii=False)}"
            f"\n\nPREVIOUS ENDING STATE\n{json.dumps(carry, ensure_ascii=False)}"
            f"\n\nTIMESTAMPED NARRATION (source data)\n{json.dumps(active, ensure_ascii=False)}"
        )
        repair = ""
        window_path = folder / f".plan-window-{index}.json"
        window_key = digest([key, prompt])
        cached = read(window_path) or {}
        for attempt in range(3):
            raw = None
            try:
                raw = cached["plan"] if attempt == 0 and cached.get("key") == window_key else (
                    await codex.structured(prompt + repair, schema, options["reasoning_effort"]))
                window = DeckPlan.model_validate(raw)
                candidate = {e.id: e for e in window.entities}
                if len(candidate) != len(window.entities):
                    raise ValueError("duplicate entity ids")
                if any(key in locked and locked[key] != value for key, value in candidate.items()):
                    raise ValueError("existing visual locks must remain identical")
                window.entities = list((locked | candidate).values())
                validate_window(window, cadence, start, end, len(frames)+1, index == chunks-1, config["continuity"])
            except (ValidationError, ValueError) as exc:
                if attempt == 2:
                    raise ValueError(f"Planner could not repair window {index+1}: {str(exc)[:650]}") from None
                issues = exc.errors(include_url=False, include_input=False, include_context=False) if isinstance(exc, ValidationError) else str(exc)
                previous = json.dumps(raw, ensure_ascii=False) if raw is not None else ""
                repair = f"\n\nINPUT TO REPAIR\n{previous}\n\nEXACT VALIDATION ISSUES\n{issues}\nReturn a complete repaired object."
            else:
                save(window_path, {"key": window_key, "plan": window.model_dump()})
                break
        locked = {e.id: e for e in window.entities}
        frames.extend(window.frames)
        title = title or window.title
    narration_for(frames, segments)
    if options["transition"]:
        for frame in frames:
            frame.transition = options["transition"]
    plan = DeckPlan(title=title, frames=frames, entities=list(locked.values()))
    result = plan.model_dump()
    save(result_path, result)
    save(meta_path, {"key": key, "plan_hash": digest(result)})
    return plan
