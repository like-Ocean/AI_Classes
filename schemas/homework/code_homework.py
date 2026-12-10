from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field


def validate_source(source: str) -> str:
    if "\x00" in source or len(source.encode("utf-8")) > 65_536:
        raise ValueError(
            "Исходный код должен занимать до 64 КиБ и не содержать нулевых байтов."
        )
    return source


Source = Annotated[str, Field(max_length=32_768), AfterValidator(validate_source)]
ExampleText = Annotated[str, Field(max_length=4_096)]
RuntimeField = Annotated[str, Field(min_length=1, max_length=100)]
Verdict = Literal[
    "passed",
    "wrong_answer",
    "compile_error",
    "runtime_error",
    "timeout",
    "output_limit",
]


class Runtime(BaseModel):
    model_config = ConfigDict(extra="forbid")
    language: RuntimeField
    version: RuntimeField
    profile: RuntimeField


class Example(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stdin: ExampleText
    stdout: ExampleText


class PublicCodeHomework(BaseModel):
    runtime: Runtime
    starter: Source
    public: list[Example] = Field(min_length=1, max_length=5)


class CodeHomework(PublicCodeHomework):
    model_config = ConfigDict(extra="forbid")
    hidden: list[Example] = Field(max_length=5)


class Solution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Source = Field(min_length=1)


class Execution(BaseModel):
    status: Literal["ok", "compile_error", "runtime_error", "timeout", "output_limit"]
    stdout: str
    stderr: str


class CaseResult(BaseModel):
    hidden: bool
    status: Verdict
    stdout: str | None = None
    diagnostic: str | None = None
