"""Configuration management for ECS SRE Assistant."""

import os
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Config:
    """Application configuration loaded from environment variables."""

    aws_region: str = field(default_factory=lambda: os.environ.get("AWS_REGION", "us-east-1"))
    aws_profile: Optional[str] = field(default_factory=lambda: os.environ.get("AWS_PROFILE"))
    ecs_cluster: Optional[str] = field(default_factory=lambda: os.environ.get("ECS_CLUSTER"))
    log_level: str = field(default_factory=lambda: os.environ.get("LOG_LEVEL", "INFO"))
    max_log_hours: int = field(
        default_factory=lambda: int(os.environ.get("MAX_LOG_HOURS", "24"))
    )
    max_tasks_to_investigate: int = field(
        default_factory=lambda: int(os.environ.get("MAX_TASKS_TO_INVESTIGATE", "10"))
    )

    def get_boto_session_kwargs(self) -> dict:
        """Get keyword arguments for boto3 session creation."""
        kwargs = {"region_name": self.aws_region}
        if self.aws_profile:
            kwargs["profile_name"] = self.aws_profile
        return kwargs


# Global config instance
config = Config()
