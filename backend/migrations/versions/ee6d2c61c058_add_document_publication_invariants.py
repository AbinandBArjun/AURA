"""Add scoped document uniqueness and a workspace corpus revision."""

from alembic import op
import sqlalchemy as sa


revision = "ee6d2c61c058"
down_revision = "625afa44aa81"
branch_labels = None
depends_on = None

CONSTRAINT = "uq_documents_workspace_checksum"


def upgrade():
    connection = op.get_bind()
    if connection.dialect.name == "postgresql":
        op.execute("LOCK TABLE documents IN SHARE ROW EXCLUSIVE MODE")
    duplicates = connection.execute(sa.text(
        "SELECT workspace_id, MIN(id) AS example_document_id, COUNT(*) AS copies "
        "FROM documents GROUP BY workspace_id, checksum_sha256 "
        "HAVING COUNT(*) > 1 ORDER BY workspace_id, MIN(id) LIMIT 10"
    )).all()
    if duplicates:
        examples = ", ".join(
            f"workspace {workspace_id}, document {document_id}, {copies} copies"
            for workspace_id, document_id, copies in duplicates
        )
        raise RuntimeError(
            "Duplicate document checksums prevent upgrade. Back up the deployment "
            f"and resolve duplicates before retrying. Up to 10 groups: {examples}"
        )

    op.add_column("workspaces", sa.Column(
        "corpus_revision", sa.BigInteger(), nullable=False, server_default="0",
    ))
    with op.batch_alter_table("documents") as batch:
        batch.create_unique_constraint(CONSTRAINT, ["workspace_id", "checksum_sha256"])


def downgrade():
    with op.batch_alter_table("documents") as batch:
        batch.drop_constraint(CONSTRAINT, type_="unique")
    op.drop_column("workspaces", "corpus_revision")
