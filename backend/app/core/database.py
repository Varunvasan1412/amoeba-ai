from typing import AsyncGenerator
from sqlmodel import SQLModel, create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from app.core.config import settings
from app.models.user import User # Ensure models are imported for metadata
from app.models.client_config import ClientConfig
from app.models.chat import ChatMessage
from app.models.chat_session import ChatSession
from app.models.chat_memory import ChatMemory
from app.models.navigation import NavigationItem
from app.models.semantic_metadata import SemanticMetadata # [NEW] v2 Semantic Layer
from app.models.allowed_relationship import AllowedRelationship # [NEW] v3 Governance Layer
from app.models.approved_join_path import ApprovedJoinPath # [NEW] v3 Governance Layer
from app.models.conversation_state import ConversationState # [NEW] v3 CRUD Layer
from app.models.field_metadata import FieldMetadata # [NEW] v4 Field Metadata Layer
from app.models.schema_metadata import SchemaMetadata # [NEW] Schema RAG Layer
from app.models.semantic_mapping import SemanticMapping # [NEW] Semantic Mapping Layer
from app.models.ai_settings import AISettings # [NEW] v6 AI Infrastructure Layer
from app.models.document import Document, DocumentChunk # [NEW] Document Knowledge Layer
from app.models.audit_log import AuditLog # [NEW] Audit Trail Layer
from app.models.table_health import TableHealth # [NEW] Table Repair Tracking Layer
from app.models.rbac import Role, Permission, RolePermissionLink # [NEW] RBAC Models
from app.models.login_audit import LoginAudit # [NEW] Login Audit Trail
from app.models.catalog import CatalogEntity, CatalogLink, AnswerFeedback, MeaningChoice # Entity catalog, feedback, learned meanings


import asyncio


# 1. Create the Link
# pool_pre_ping=True helps prevent "closed connection" errors
engine = create_async_engine(
    settings.DATABASE_URL, 
    echo=False,
    pool_pre_ping=True,
    pool_size=20,
    max_overflow=10
)

# 2. Session Factory
async_session = sessionmaker(
    engine, class_=AsyncSession, expire_on_commit=False
)

# 3. Dependency
async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with async_session() as session:
        yield session

# 4. Init DB
async def init_db():
    async with engine.begin() as conn:
        # Enable pgvector extension before creating tables (only if using postgres)
        if "postgresql" in str(conn.engine.url):
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        
        # Create tables (Handles new tables only)
        await conn.run_sync(SQLModel.metadata.create_all)
        
        # Manual Migrations for existing tables (Handles column updates)
        # Using database-agnostic checks where possible
        print("🛠️ Checking for schema updates...")

        # ClientConfig flags added 2026-09-16 (create_all never adds columns to existing tables).
        # Without them every chat message fails with "column clientconfig.assistant_enabled does not exist".
        if "postgresql" in str(conn.engine.url):
            for col in ("assistant_enabled", "operations_enabled"):
                try:
                    await conn.execute(text(f"ALTER TABLE clientconfig ADD COLUMN IF NOT EXISTS {col} BOOLEAN NOT NULL DEFAULT TRUE"))
                except Exception as e:
                    print(f"  Notice adding clientconfig.{col}: {e}")
        
        # 1. Update 'users' table
        try:
            # Check for email column in users
            res = await conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'users' AND column_name = 'email'"
            ))
            if not res.fetchone():
                await conn.execute(text("ALTER TABLE users ADD COLUMN email VARCHAR(255) UNIQUE"))
            
            # Check for is_platform_user
            res = await conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'users' AND column_name = 'is_platform_user'"
            ))
            if not res.fetchone():
                await conn.execute(text("ALTER TABLE users ADD COLUMN is_platform_user BOOLEAN DEFAULT FALSE"))
            
            # Check for client_id
            res = await conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'users' AND column_name = 'client_id'"
            ))
            if not res.fetchone():
                await conn.execute(text("ALTER TABLE users ADD COLUMN client_id INTEGER"))
        except Exception as e:
            print(f"Users migration notice: {e}")

        # 1.5 Update 'semantic_metadata' table
        try:
            # Check for enum_mappings column
            res = await conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'semantic_metadata' AND column_name = 'enum_mappings'"
            ))
            if not res.fetchone():
                await conn.execute(text("ALTER TABLE semantic_metadata ADD COLUMN enum_mappings JSON"))
        except Exception as e:
            print(f"SemanticMetadata migration notice: {e}")

        # 1.6 Update 'semanticmapping' table
        try:
            # Check for ui_columns column
            res = await conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'semanticmapping' AND column_name = 'ui_columns'"
            ))
            if not res.fetchone():
                await conn.execute(text("ALTER TABLE semanticmapping ADD COLUMN ui_columns VARCHAR"))
                
            # Check for default_filter column
            res = await conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'semanticmapping' AND column_name = 'default_filter'"
            ))
            if not res.fetchone():
                await conn.execute(text("ALTER TABLE semanticmapping ADD COLUMN default_filter VARCHAR"))
                
            # Check for base_query column
            res = await conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'semanticmapping' AND column_name = 'base_query'"
            ))
            if not res.fetchone():
                await conn.execute(text("ALTER TABLE semanticmapping ADD COLUMN base_query TEXT"))
                
            # Check for required_joins column
            res = await conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'semanticmapping' AND column_name = 'required_joins'"
            ))
            if not res.fetchone():
                await conn.execute(text("ALTER TABLE semanticmapping ADD COLUMN required_joins TEXT"))

            # Check for tab_group column
            res = await conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'semanticmapping' AND column_name = 'tab_group'"
            ))
            if not res.fetchone():
                await conn.execute(text("ALTER TABLE semanticmapping ADD COLUMN tab_group VARCHAR(100)"))
        except Exception as e:
            print(f"SemanticMapping migration notice: {e}")

        # 2. Update 'clientconfig' table
        try:
            # Check for company_code
            res = await conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'clientconfig' AND column_name = 'company_code'"
            ))
            if not res.fetchone():
                await conn.execute(text("ALTER TABLE clientconfig ADD COLUMN company_code VARCHAR(255) UNIQUE"))
            
            # Check for created_at
            res = await conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'clientconfig' AND column_name = 'created_at'"
            ))
            if not res.fetchone():
                now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
                await conn.execute(text(f"ALTER TABLE clientconfig ADD COLUMN created_at VARCHAR(255) DEFAULT '{now}'"))
            
            # Ensure no NULLs in existing rows
            now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
            await conn.execute(text(f"UPDATE clientconfig SET created_at = '{now}' WHERE created_at IS NULL"))
            
            # Check for total_tokens_used
            res = await conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'clientconfig' AND column_name = 'total_tokens_used'"
            ))
            if not res.fetchone():
                await conn.execute(text("ALTER TABLE clientconfig ADD COLUMN total_tokens_used INTEGER DEFAULT 0"))
            # Check for schema_rag_enabled
            res = await conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'clientconfig' AND column_name = 'schema_rag_enabled'"
            ))
            if not res.fetchone():
                await conn.execute(text("ALTER TABLE clientconfig ADD COLUMN schema_rag_enabled BOOLEAN DEFAULT FALSE"))
            
            # Check for schema_synced
            res = await conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'clientconfig' AND column_name = 'schema_synced'"
            ))
            if not res.fetchone():
                await conn.execute(text("ALTER TABLE clientconfig ADD COLUMN schema_synced BOOLEAN DEFAULT FALSE"))
                
        except Exception as e:
            print(f"ClientConfig migration notice: {e}")

        # 3. Update 'field_metadata' table
        try:
            field_cols = [
                ("storage_type", "VARCHAR DEFAULT 'string'"),
                ("is_primary_date", "BOOLEAN DEFAULT FALSE"),
                ("synonyms", "TEXT"),
                ("required", "BOOLEAN DEFAULT FALSE"),
                ("readonly", "BOOLEAN DEFAULT FALSE"),
                ("is_visible", "BOOLEAN DEFAULT TRUE"),
                ("default_value", "VARCHAR"),
                ("data_source_table", "VARCHAR"),
                ("value_column", "VARCHAR"),
                ("display_column", "VARCHAR"),
            ]
            for col_name, col_type in field_cols:
                try:
                    async with conn.begin_nested():
                        res = await conn.execute(text(
                            f"SELECT column_name FROM information_schema.columns WHERE table_name = 'field_metadata' AND column_name = '{col_name}'"
                        ))
                        if not res.fetchone():
                            await conn.execute(text(f"ALTER TABLE field_metadata ADD COLUMN {col_name} {col_type}"))
                            print(f"  ✅ Added '{col_name}' to field_metadata")
                except Exception as inner_e:
                    print(f"  Notice checking/adding {col_name} in field_metadata: {inner_e}")
        except Exception as e:
            print(f"FieldMetadata migration notice: {e}")

        # 4. Update 'navigationitem' table (pgvector)
        try:
            res = await conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'navigationitem' AND column_name = 'embedding'"
            ))
            if not res.fetchone():
                if "postgresql" in str(conn.engine.url):
                    await conn.execute(text("ALTER TABLE navigationitem ADD COLUMN embedding vector(1536)"))
                print("  Added 'embedding' vector column to navigationitem")

            # Clean up legacy project folder prefixes (e.g. /newlook/) and deduplicate
            await conn.execute(text(
                "UPDATE navigationitem SET path = REGEXP_REPLACE(path, '^/(newlook|varun_sterling|sterling_company)/', '/') WHERE path ~ '^/(newlook|varun_sterling|sterling_company)/'"
            ))
            await conn.execute(text("""
                DELETE FROM navigationitem a USING navigationitem b
                WHERE a.id < b.id 
                  AND a.client_id = b.client_id 
                  AND a.path = b.path
            """))
        except Exception as e:
            print(f"NavigationItem migration notice: {e}")

        # 5. Update 'allowed_relationships' table (Phase 3 Lifecycle)
        try:
            # We use a nested transaction (savepoint) so that a failure (like column already exists) doesn't abort the outer transaction
            async with conn.begin_nested():
                res = await conn.execute(text(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'allowed_relationships' AND column_name = 'approval_status'"
                ))
                if not res.fetchone():
                    await conn.execute(text("ALTER TABLE allowed_relationships ADD COLUMN approval_status VARCHAR DEFAULT NULL"))
                    print("  ✅ Added 'approval_status' to allowed_relationships")
                
                # Backfill rules: 
                # Only backfill is_enabled=False legacy connections to 'discovered'
                # Do NOT backfill is_enabled=True legacy connections to 'approved', leave as NULL for legacy compatibility
                if "postgresql" in str(conn.engine.url):
                    await conn.execute(text("UPDATE allowed_relationships SET approval_status = 'discovered' WHERE is_enabled = false AND (approval_status IS NULL OR approval_status = '')"))
                else:
                    await conn.execute(text("UPDATE allowed_relationships SET approval_status = 'discovered' WHERE is_enabled = 0 AND (approval_status IS NULL OR approval_status = '')"))
        except Exception as e:
            print(f"AllowedRelationship migration notice: {e}")

    # Seed RBAC Data
    from app.services.rbac_service import seed_rbac_data
    await seed_rbac_data()
        
    # Wait for tables to be ready
    await asyncio.sleep(1)

async def test_connection():
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
            print("Database connection verified.")
    except Exception as e:
        print(f"Database connection failed: {e}")

async def wait_for_db(retries=10):
    while retries > 0:
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
                print("Database is UP.")
                return True
        except Exception as e:
            retries -= 1
            print(f"Database connection failed. Retrying in 2s... ({retries} left)")
            print(f"Error: {e}")
            await asyncio.sleep(2)
    
    if retries == 0:
        print("Could not connect to Database after multiple retries.")
