"""Read-only MCP server scoped to one explicitly authorized case."""
import os

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

from .accounts import digest
from .evidence_policy import public_case
from .jobs import calculate_file
from .research import compare_version, local_laws, search_docket
from .storage import database
from .workspace import require_material, validate_docket

load_dotenv()
server = FastMCP("tingsong")


def scoped_case(db):
    token = os.getenv("COURT_MCP_TOKEN", "")
    if not token:
        raise ValueError("请配置案件专用的 MCP 访问令牌。")
    case = db.execute("""
        SELECT c.id,c.docket FROM court_mcp_tokens t JOIN court_cases c ON c.id=t.case_id
        WHERE t.token_hash=%s AND t.expires_at>now()
    """, (digest(token),)).fetchone()
    if not case:
        raise ValueError("MCP 访问令牌已过期或无效。")
    return case


@server.tool()
def find_submitted_evidence(query: str, topic: str = "") -> dict:
    """Search only the case's confirmed, submitted evidence and related local legal notes."""
    with database() as db:
        case = scoped_case(db)
    return {"evidence": search_docket(validate_docket(case["docket"]), query[:300], topic),
            "laws": local_laws(topic)}


@server.tool()
def check_law_dates(occurred: str, effective: str, ends: str = "") -> dict:
    """Compare ISO case and law version dates. The input dates must come from a verified source."""
    with database() as db:
        scoped_case(db)
    return {"status": compare_version(occurred, effective, ends)}


@server.tool()
def analyze_confirmed_csv(evidence_code: str, recipe: str) -> dict:
    """Run a bounded, reproducible transfers or timeline calculation on a confirmed CSV."""
    if recipe not in {"transfers", "timeline"}:
        raise ValueError("请选择 transfers 或 timeline。")
    with database() as db:
        case = scoped_case(db)
        if evidence_code not in {e.id for e in public_case(validate_docket(case["docket"])).evidence}:
            raise ValueError("该材料尚未提交或文字尚未核对。")
        material = db.execute("""
            SELECT id FROM court_materials WHERE case_id=%s AND evidence_code=%s
            AND version>0 AND media_type='text/csv'
        """, (case["id"], evidence_code)).fetchone()
    if not material:
        raise ValueError("未找到这个案件已确认的 CSV 材料。")
    return calculate_file(material["id"], recipe)


if __name__ == "__main__":
    server.run(transport="stdio")
