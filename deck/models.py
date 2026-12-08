from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=60)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Transition = Literal["cut", "dissolve", "dark_dip", "camera_push", "feathered_reveal"]
Effort = Literal["none", "low", "medium", "high", "xhigh", "max"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Cadence(Contract, frozen=True):
    target_sec: float = Field(gt=0)
    min_sec: float = Field(ge=0.1)
    max_sec: float = Field(gt=0)

    @model_validator(mode="after")
    def ordered(self):
        if not self.min_sec <= self.target_sec <= self.max_sec:
            raise ValueError("Cadence must satisfy min <= target <= max.")
        return self


class GenreConfig(Contract, frozen=True):
    id: Slug
    name: Text
    description: Text
    accent_color: Annotated[str, StringConstraints(pattern=r"^#[\da-fA-F]{6}$")]
    cadence: Cadence
    continuity: bool
    text_policy: Literal["none", "diegetic_only", "slide_copy"]
    default_transition: Transition
    image_quality: Literal["low", "medium", "high"]


class Narration(Contract):
    start: float
    end: float
    text: Text


class EntityLock(Contract):
    id: Slug
    name: Text
    type: Literal["character", "location", "prop"]
    description: Text


class FrameSpec(Contract):
    index: int = Field(ge=1)
    start: float
    end: float
    spoken_text: str
    scene_beat: Text
    image_prompt: Annotated[Text, Field(max_length=6000)]
    entity_ids: list[str]
    transition: Transition


class DeckPlan(Contract):
    title: Text
    entities: list[EntityLock]
    frames: list[FrameSpec]


class Options(Contract):
    genre_id: Slug
    language: Literal["en", "hi"] = "en"
    transition: Transition | None = None
    reasoning_effort: Effort = "low"
    image_workers: int | None = Field(default=None, ge=1, le=8)
    vision_qa: bool | None = None
    custom_note: str = Field(default="", max_length=2000)
    channel_slug: Slug | None = None


class Reroll(Contract):
    image_prompt: Annotated[Text, Field(max_length=6000)] | None = None


class Channel(Options):
    slug: Slug
    name: Text


class Batch(Contract):
    date: str | None = None
    channel_slug: Slug | None = None
