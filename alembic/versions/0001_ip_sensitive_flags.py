"""IP sensitive flags: tables, indexes and disposition state machine

Revision ID: 0001_ip_sensitive_flags
Revises:
Create Date: 2026-12-07
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_ip_sensitive_flags"
down_revision = None
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB


def _common() -> list[sa.Column]:
    return [
        sa.Column("id", UUID, primary_key=True),
        sa.Column("org_id", UUID, nullable=False),
        sa.Column("site_id", UUID, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    ]


def upgrade() -> None:
    op.create_table(
        "ip_projects",
        *_common(),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status in ('draft','ready','published','archived')", name="ck_ip_projects_status"),
    )
    op.create_index("ix_ip_projects_org_id", "ip_projects", ["org_id"])
    op.create_index("ix_ip_projects_site_id", "ip_projects", ["site_id"])
    op.create_index("ix_ip_projects_org_status", "ip_projects", ["org_id", "status"])

    op.create_table(
        "ip_sensitivity_rules",
        *_common(),
        sa.Column("flag_type", sa.String(24), nullable=False),
        sa.Column("require_disposition", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("description", sa.String(200), nullable=True),
        sa.UniqueConstraint("org_id", "flag_type", "site_id", name="uq_rule_org_type_site"),
        sa.CheckConstraint(
            "flag_type in ('personal_info','third_party_brand','copyright','medical_claim','financial_claim','other')",
            name="ck_ip_rules_flag_type",
        ),
    )
    op.create_index("ix_ip_sensitivity_rules_org_id", "ip_sensitivity_rules", ["org_id"])
    op.create_index("ix_ip_sensitivity_rules_site_id", "ip_sensitivity_rules", ["site_id"])

    op.create_table(
        "ip_sensitive_flags",
        *_common(),
        sa.Column("project_id", UUID, sa.ForeignKey("ip_projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("fragment_text", sa.Text, nullable=False),
        sa.Column("flag_type", sa.String(24), nullable=False),
        sa.Column("source", sa.String(16), nullable=False, server_default="auto"),
        sa.Column("context_before", sa.Text, nullable=False, server_default=""),
        sa.Column("context_after", sa.Text, nullable=False, server_default=""),
        sa.Column("disposition", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("disposition_note", sa.Text, nullable=True),
        sa.Column("disposed_by", sa.String(64), nullable=True),
        sa.Column("disposed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.CheckConstraint(
            "disposition in ('pending','keep','remove','need_license')", name="ck_ip_flags_disposition"
        ),
        sa.CheckConstraint("source in ('auto','manual')", name="ck_ip_flags_source"),
        sa.CheckConstraint(
            "flag_type in ('personal_info','third_party_brand','copyright','medical_claim','financial_claim','other')",
            name="ck_ip_flags_flag_type",
        ),
    )
    op.create_index("ix_ip_sensitive_flags_org_id", "ip_sensitive_flags", ["org_id"])
    op.create_index("ix_ip_sensitive_flags_site_id", "ip_sensitive_flags", ["site_id"])
    op.create_index("ix_ip_sensitive_flags_project_id", "ip_sensitive_flags", ["project_id"])
    op.create_index("ix_ip_flags_project_disposition", "ip_sensitive_flags", ["project_id", "disposition"])

    op.create_table(
        "ip_output_assets",
        *_common(),
        sa.Column("project_id", UUID, sa.ForeignKey("ip_projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("asset_type", sa.String(16), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("is_stale", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("stale_reason", sa.Text, nullable=True),
        sa.Column("stale_hits", JSONB, nullable=True),
        sa.Column("stale_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "asset_type in ('chapter','show_intro','golden_quote','clip_subtitle')", name="ck_ip_assets_type"
        ),
    )
    op.create_index("ix_ip_output_assets_org_id", "ip_output_assets", ["org_id"])
    op.create_index("ix_ip_output_assets_site_id", "ip_output_assets", ["site_id"])
    op.create_index("ix_ip_output_assets_project_id", "ip_output_assets", ["project_id"])
    op.create_index("ix_ip_assets_project_stale", "ip_output_assets", ["project_id", "is_stale"])

    op.create_table(
        "ip_flag_audit_logs",
        *_common(),
        sa.Column("project_id", UUID, nullable=False),
        sa.Column("flag_id", UUID, nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("actor_id", sa.String(64), nullable=False),
        sa.Column("actor_role", sa.String(32), nullable=False),
        sa.Column("status_before", sa.String(16), nullable=True),
        sa.Column("status_after", sa.String(16), nullable=True),
        sa.Column("note", sa.Text, nullable=True),
        sa.Column("detail", JSONB, nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("action in ('flag_created','disposed')", name="ck_ip_audit_action"),
    )
    op.create_index("ix_ip_flag_audit_logs_org_id", "ip_flag_audit_logs", ["org_id"])
    op.create_index("ix_ip_flag_audit_logs_site_id", "ip_flag_audit_logs", ["site_id"])
    op.create_index("ix_ip_flag_audit_logs_project_id", "ip_flag_audit_logs", ["project_id"])
    op.create_index("ix_ip_flag_audit_logs_flag_id", "ip_flag_audit_logs", ["flag_id"])
    op.create_index("ix_ip_audit_flag_time", "ip_flag_audit_logs", ["flag_id", "occurred_at"])


def downgrade() -> None:
    op.drop_table("ip_flag_audit_logs")
    op.drop_table("ip_output_assets")
    op.drop_table("ip_sensitive_flags")
    op.drop_table("ip_sensitivity_rules")
    op.drop_table("ip_projects")