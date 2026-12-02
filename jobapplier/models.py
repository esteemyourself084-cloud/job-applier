from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields

from .util import fingerprint, sha


@dataclass
class Job:
    source: str
    title: str
    company: str
    url: str
    location: str = ""
    description: str = ""
    apply_url: str = ""
    posted: str = ""
    salary: str = ""
    external_id: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def id(self) -> str:
        return sha(f"{self.source}:{self.external_id or self.url}")[:12]

    @property
    def fp(self) -> str:
        return fingerprint(self.company, self.title, self.location)

    @property
    def target_url(self) -> str:
        return self.apply_url or self.url

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Job":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})

    def as_prompt(self, limit: int = 9000) -> str:
        return (f"Title: {self.title}\nCompany: {self.company}\nLocation: {self.location}\n"
                f"Salary: {self.salary or 'n/a'}\nURL: {self.url}\n\n"
                f"Description:\n{self.description[:limit]}")
