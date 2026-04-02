"""
ChatToLua — Interactive Test UI

Run with:
    streamlit run ui/app.py
"""
import sys
from pathlib import Path

import streamlit as st
from code_editor import code_editor

sys.path.insert(0, str(Path(__file__).parent.parent))

from extraction.llm_extractor import LLMExtractor
from normaliser.text_normaliser import normalise
from sandbox.lua_sandbox import run as sandbox_run
from verification.self_verifier import SelfVerifier
from scripts.script_library import ScriptLibrary
from serialisation.lua_serialiser import LuaSerialiser
from validation.validator import Validator

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------

st.set_page_config(page_title="ChatToLua — Modulus Robotics", layout="wide", initial_sidebar_state="expanded")

# ── Brand theme ──────────────────────────────────────────────────────────────
st.markdown("""
<style>
/* ── Modulus Robotics colour palette ──────────────────────── */
:root {
  --mr-bg:      #08080e;
  --mr-surface: #10101a;
  --mr-border:  #1c1c2e;
  --mr-cyan:    #00e5ff;
  --mr-purple:  #8b5cf6;
  --mr-text:    #e2e8f0;
  --mr-muted:   #64748b;
}

/* ── Global backgrounds ── */
[data-testid="stAppViewContainer"],
[data-testid="stMain"],
.main .block-container          { background: var(--mr-bg) !important; }
[data-testid="stHeader"]        { background: var(--mr-bg) !important; border-bottom: 1px solid var(--mr-border); }
[data-testid="stSidebar"]       { background: var(--mr-surface) !important; border-right: 1px solid var(--mr-border); }
[data-testid="stSidebar"] > div { background: var(--mr-surface) !important; }

/* ── Typography ── */
h1 { color: var(--mr-cyan) !important; letter-spacing: .03em; }
h2, h3 { color: var(--mr-text) !important; }
p, li, label, .stMarkdown,
[data-testid="stCaption"]       { color: var(--mr-muted) !important; }
.stCaption                      { color: var(--mr-muted) !important; }

/* ── Sidebar text ── */
[data-testid="stSidebar"] *     { color: var(--mr-text) !important; }
[data-testid="stSidebar"] .stCaption { color: var(--mr-muted) !important; }

/* ── Primary button (cyan) ── */
.stButton > button[kind="primary"] {
  background: transparent !important;
  border: 1px solid var(--mr-cyan) !important;
  color: var(--mr-cyan) !important;
  font-weight: 600;
  letter-spacing: .05em;
  text-transform: uppercase;
  font-size: .8rem;
  transition: background .18s, color .18s;
}
.stButton > button[kind="primary"]:hover {
  background: var(--mr-cyan) !important;
  color: #000 !important;
}

/* ── Secondary buttons (purple) ── */
.stButton > button:not([kind="primary"]) {
  background: transparent !important;
  border: 1px solid var(--mr-purple) !important;
  color: var(--mr-purple) !important;
}
.stButton > button:not([kind="primary"]):hover {
  background: var(--mr-purple) !important;
  color: #fff !important;
}

/* ── Alert boxes ── */
[data-testid="stAlert"][data-baseweb="notification"] { background: var(--mr-surface) !important; }
div[data-testid="stAlert"] > div { border-left: 3px solid var(--mr-cyan) !important; }

/* ── Code blocks ── */
[data-testid="stCode"], .stCode pre {
  background: var(--mr-surface) !important;
  border: 1px solid var(--mr-border) !important;
}

/* ── JSON viewer ── */
[data-testid="stJson"] { background: var(--mr-surface) !important; border: 1px solid var(--mr-border) !important; }

/* ── Dividers ── */
hr { border-color: var(--mr-border) !important; }

/* ── Selectbox / inputs ── */
[data-baseweb="select"] > div,
[data-baseweb="input"] input,
[data-baseweb="textarea"] textarea,
[data-testid="stTextInputRootElement"] input,
[data-testid="stNumberInputField"] input {
  background: var(--mr-surface) !important;
  color: var(--mr-text) !important;
  border-color: var(--mr-border) !important;
}

/* ── Number input — wrapper, step buttons, icons ── */
[data-testid="stNumberInput"],
[data-testid="stNumberInput"] > div,
[data-testid="stNumberInput"] button,
[data-baseweb="input"],
[data-baseweb="input"] > div {
  background: var(--mr-surface) !important;
  border-color: var(--mr-border) !important;
  color: var(--mr-text) !important;
}
[data-testid="stNumberInput"] button svg { fill: var(--mr-text) !important; }

/* ── Text input wrapper ── */
[data-testid="stTextInput"],
[data-testid="stTextInput"] > div {
  background: var(--mr-surface) !important;
  border-color: var(--mr-border) !important;
}

/* ── Form container ── */
[data-testid="stForm"] {
  background: var(--mr-surface) !important;
  border: 1px solid var(--mr-border) !important;
  border-radius: 6px;
}

/* ── Expander ── */
[data-testid="stExpander"] {
  background: var(--mr-surface) !important;
  border: 1px solid var(--mr-border) !important;
}

/* ── Scrollbar ── */
* { scrollbar-width: thin; scrollbar-color: var(--mr-border) transparent; }

/* ── Lua syntax highlighting (Prism.js tokens inside st.code blocks) ── */
/* Default code text */
[data-testid="stCode"] code { color: var(--mr-text) !important; }
/* Keywords: repeat, until, while, do, end, if, then, else, for, local, not, and, or */
[data-testid="stCode"] .token.keyword    { color: #67e8f9 !important; font-weight: 600; }
/* Function calls (robot.*) */
[data-testid="stCode"] .token.function   { color: #c4b5fd !important; }
/* String literals ("open", "close", "standby", …) */
[data-testid="stCode"] .token.string     { color: #86efac !important; }
/* Numeric literals */
[data-testid="stCode"] .token.number     { color: #fcd34d !important; }
/* Comments (-- …) */
[data-testid="stCode"] .token.comment    { color: #475569 !important; font-style: italic; }
/* Operators (==, >=, <, …) */
[data-testid="stCode"] .token.operator   { color: #94a3b8 !important; }
/* Punctuation (parentheses, braces, commas) */
[data-testid="stCode"] .token.punctuation { color: #64748b !important; }
</style>
""", unsafe_allow_html=True)

# ── Page header ──────────────────────────────────────────────────────────────
st.markdown("""
<div style="display:flex;align-items:center;gap:14px;padding:4px 0 18px">
  <div style="width:38px;height:38px;border-radius:8px;background:linear-gradient(135deg,#00e5ff 0%,#8b5cf6 100%);display:flex;align-items:center;justify-content:center;font-size:20px;font-weight:900;color:#000;font-family:monospace;flex-shrink:0">M</div>
  <div>
    <div style="font-size:1.3rem;font-weight:700;color:#00e5ff;letter-spacing:.04em;line-height:1.1">ChatToLua</div>
    <div style="font-size:.75rem;color:#64748b;letter-spacing:.08em;text-transform:uppercase">Modulus Robotics · Natural language → Lua</div>
  </div>
</div>
""", unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# Completions — full templates with real default values
# ---------------------------------------------------------------------------

_COMPLETIONS = [
    # Full command templates
    {"caption": "Move",            "value": "Move to x 0.0 y 0.0 z 0.0.",                                                                            "meta": "command", "score": 300},
    {"caption": "Move+orient",     "value": "Move to x 0.0 y 0.0 z 0.0 roll 0 degrees pitch 0 degrees yaw 0 degrees.",                               "meta": "command", "score": 290},
    {"caption": "Open gripper",    "value": "Open the gripper.",                                                                                      "meta": "command", "score": 280},
    {"caption": "Close gripper",   "value": "Close the gripper.",                                                                                     "meta": "command", "score": 280},
    {"caption": "Set tip speed",   "value": "Set tip speed to 0.1 m/s.",                                                                              "meta": "command", "score": 270},
    {"caption": "Set joint speed", "value": "Set joint 1 speed to 0.5 rad/s.",                                                                        "meta": "command", "score": 270},
    {"caption": "Repeat",          "value": "Repeat 3 times:\n  - Open the gripper.",                                                                 "meta": "control", "score": 260},
    {"caption": "While",           "value": "While gripper force is above 10 N:\n  - Open the gripper.",                                              "meta": "control", "score": 250},
    {"caption": "If",              "value": "If gripper force is above 10 N:\n  - Open the gripper.",                                                 "meta": "control", "score": 250},
    {"caption": "If/Otherwise",    "value": "If gripper force is above 10 N:\n  - Open the gripper.\nOtherwise:\n  - Close the gripper.",              "meta": "control", "score": 240},
    # Sensors (useful when editing condition lines)
    {"caption": "gripper force",   "value": "gripper force",  "meta": "sensor",   "score": 110},
    {"caption": "gripper state",   "value": "gripper state",  "meta": "sensor",   "score": 110},
    {"caption": "joint 1 angle",   "value": "joint 1 angle",  "meta": "sensor",   "score": 110},
    {"caption": "joint 2 angle",   "value": "joint 2 angle",  "meta": "sensor",   "score": 110},
    {"caption": "joint 3 angle",   "value": "joint 3 angle",  "meta": "sensor",   "score": 110},
    # Operators
    {"caption": "above",           "value": "above",          "meta": "operator", "score": 100},
    {"caption": "below",           "value": "below",          "meta": "operator", "score": 100},
    {"caption": "equal to",        "value": "equal to",       "meta": "operator", "score": 100},
    {"caption": "at most",         "value": "at most",        "meta": "operator", "score": 100},
    {"caption": "at least",        "value": "at least",       "meta": "operator", "score": 100},
    # Units
    {"caption": "degrees",         "value": "degrees",        "meta": "unit",     "score": 90},
    {"caption": "rad",             "value": "rad",            "meta": "unit",     "score": 90},
]

# ---------------------------------------------------------------------------
# Pipeline helpers  (defined before sidebar so sidebar code can call them)
# ---------------------------------------------------------------------------

@st.cache_resource(show_spinner=False)
def get_script_library(): return ScriptLibrary()

@st.cache_resource(show_spinner=False)
def get_history_store():
    from history.history_store import HistoryStore
    return HistoryStore()

@st.cache_resource(show_spinner=False)
def get_position_registry(set_name: str = "positions"):
    from positions.position_registry import PositionRegistry
    return PositionRegistry(set_name=set_name)

@st.cache_resource(show_spinner=False)
def get_extractor(m, position_set: str = "positions"):
    ex = LLMExtractor(
        script_library=get_script_library(),
        position_registry=get_position_registry(position_set),
    )
    ex._model = m
    return ex

@st.cache_resource
def get_validator():  return Validator()

@st.cache_resource
def get_serialiser(): return LuaSerialiser()

# ---------------------------------------------------------------------------
# Session state — initialise before sidebar so sidebar can reference these
# ---------------------------------------------------------------------------

if "active_position_set" not in st.session_state:
    st.session_state.active_position_set = "positions"

# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

with st.sidebar:
    st.markdown('<p style="color:#00e5ff;font-weight:700;font-size:1rem;letter-spacing:.06em;text-transform:uppercase;margin-bottom:4px">Settings</p>', unsafe_allow_html=True)
    model = st.selectbox(
        "Ollama model",
        ["llama3.1:8b", "qwen2.5:3b", "qwen2.5:7b", "qwen3:8b", "llama3.2:latest"],
        index=0,
    )
    st.caption("Make sure Ollama is running locally on port 11434.")
    st.divider()
    with st.expander("Command reference", expanded=False):
        st.markdown("""
**Position** — describe where to move in natural language:
> *"move to x 0.3 y 0.1 z 0.5"*
> *"go to 0.3, 0.1, 0.5 with pitch 90 degrees"*

**Gripper:**
> *"open the gripper"* · *"close it"*

**Speed limits:**
> *"set tip speed to 0.1 m/s"*
> *"limit joint 3 to 0.5 rad/s"*

**Control flow:**
> *"repeat 3 times: open the gripper then close the gripper"*
> *"while gripper force is below 10 N: close the gripper"*
> *"if gripper force > 5 N: open the gripper, otherwise close it"*

Values are accepted in any unit — degrees, rad, mm, cm, etc.
""")
    st.divider()
    st.markdown('<p style="color:#00e5ff;font-weight:700;font-size:.9rem;letter-spacing:.06em;text-transform:uppercase;margin-bottom:4px">Named Positions</p>', unsafe_allow_html=True)
    st.caption("Saved reference points — not scripts. Use them in commands: *\"move to home\"*, *\"move above pick_position\"*.")

    from positions.position_registry import PositionRegistry as _PR
    from validation.validator import load_config as _load_robot_config

    # ── Set selector ───────────────────────────────────────────────
    _existing_sets = _PR.list_sets()
    if not _existing_sets:
        _existing_sets = ["positions"]   # guarantee at least the default exists

    _active_set = st.selectbox(
        "Position set",
        options=_existing_sets,
        index=_existing_sets.index(st.session_state.active_position_set)
              if st.session_state.active_position_set in _existing_sets else 0,
        key="position_set_selector",
        label_visibility="collapsed",
    )
    if _active_set != st.session_state.active_position_set:
        st.session_state.active_position_set = _active_set
        st.rerun()

    # ── New set form ───────────────────────────────────────────────
    with st.expander("New set", expanded=False):
        with st.form("new_set_form"):
            _new_set_name = st.text_input("Set name", placeholder="e.g. workspace_a")
            if st.form_submit_button("Create", use_container_width=True):
                _ns = _new_set_name.strip()
                if not _ns:
                    st.error("Enter a set name.")
                elif _ns in _existing_sets:
                    st.error(f"Set '{_ns}' already exists.")
                else:
                    _PR(set_name=_ns)   # __init__ creates the directory
                    st.session_state.active_position_set = _ns
                    st.rerun()

    _reg = get_position_registry(st.session_state.active_position_set)

    # ── Saved positions list (always visible) ─────────────────────
    _saved_positions = _reg.list_all()
    if _saved_positions:
        for _p in _saved_positions:
            _c1, _c2 = st.columns([4, 1])
            _c1.markdown(
                f"**{_p.name}**  \n"
                f"<span style='font-size:.75rem;color:#64748b'>"
                f"x={_p.x:.3f} &nbsp; y={_p.y:.3f} &nbsp; z={_p.z:.3f}"
                f"&nbsp;&nbsp; r={_p.roll:.3f} &nbsp; p={_p.pitch:.3f} &nbsp; y={_p.yaw:.3f}"
                f"</span>",
                unsafe_allow_html=True,
            )
            if _c2.button("Del", key=f"delpos_{_active_set}_{_p.name}"):
                _reg.delete(_p.name)
                st.rerun()
    else:
        st.caption("No positions in this set yet.")

    # ── Lua file viewer ────────────────────────────────────────────
    if _saved_positions and _reg.lua_path.exists():
        with st.expander(f"{_active_set}.lua", expanded=False):
            st.code(_reg.lua_path.read_text(encoding="utf-8"), language="lua")

    # ── Add position form ──────────────────────────────────────────
    with st.expander("Add position", expanded=False):
        with st.form("add_position_form"):
            pos_name = st.text_input("Name", placeholder="e.g. pick_position, home")
            c1, c2, c3 = st.columns(3)
            px = c1.number_input("x (m)",       value=0.0, format="%g")
            py = c2.number_input("y (m)",       value=0.0, format="%g")
            pz = c3.number_input("z (m)",       value=0.5, format="%g")
            c4, c5, c6 = st.columns(3)
            pr = c4.number_input("roll (rad)",  value=0.0, format="%g")
            pp = c5.number_input("pitch (rad)", value=0.0, format="%g")
            pw = c6.number_input("yaw (rad)",   value=0.0, format="%g")
            if st.form_submit_button("Save position", use_container_width=True):
                if not pos_name.strip():
                    st.error("Enter a position name.")
                else:
                    try:
                        _reg.save(pos_name.strip(), px, py, pz, pr, pp, pw,
                                  limits=_load_robot_config())
                        st.success(f"Saved '{pos_name.strip()}'")
                        st.rerun()
                    except ValueError as e:
                        st.error(str(e))
    st.divider()
    st.markdown("**Tips**\n- Start typing to see completions\n- **Ctrl+Space** to open suggestions manually\n- Double-click a value to select it")

# ---------------------------------------------------------------------------
# Session state
# ---------------------------------------------------------------------------

if "editor_content" not in st.session_state:
    st.session_state.editor_content = ""
if "pipeline_result" not in st.session_state:
    st.session_state.pipeline_result = None
if "script_params" not in st.session_state:
    st.session_state.script_params = []        # list of {"id": int, "name": str, "default": float}
if "accumulated_commands" not in st.session_state:
    st.session_state.accumulated_commands = []  # list of RobotCommand objects
if "accumulated_params" not in st.session_state:
    st.session_state.accumulated_params = []    # list of {"id", "name", "default", "field"}
if "chat_history" not in st.session_state:
    st.session_state.chat_history = get_history_store().load_all()
    # Each entry: {"timestamp": str, "input": str, "command_count": int,
    #              "latency": float, "result": dict}
if "sandbox_result" not in st.session_state:
    st.session_state.sandbox_result = None
if "sandbox_lua_hash" not in st.session_state:
    st.session_state.sandbox_lua_hash = None
if "confidence_approved_hash" not in st.session_state:
    st.session_state.confidence_approved_hash = None
if "self_verify_result" not in st.session_state:
    st.session_state.self_verify_result = None
if "self_verify_hash" not in st.session_state:
    st.session_state.self_verify_hash = None

# ---------------------------------------------------------------------------
# Sandbox console renderer
# ---------------------------------------------------------------------------

def _render_sandbox(sb) -> None:
    """Render a SandboxResult as a styled console panel."""

    # ── Status badge ──────────────────────────────────────────────────
    if sb.limit_reached:
        badge_color = "#f59e0b"
        badge_text  = "⚠ LOOP LIMIT"
        badge_note  = f"Execution stopped after {sb.total_call_count:,} calls — infinite loop in while/until."
    elif sb.success:
        badge_color = "#22c55e"
        badge_text  = "✓ PASS"
        badge_note  = ""
    else:
        badge_color = "#ef4444"
        badge_text  = "✗ FAIL"
        badge_note  = ""

    meta = f"{sb.total_call_count} call{'s' if sb.total_call_count != 1 else ''} · {sb.duration_ms:.1f} ms"

    st.markdown(
        f'<div style="display:flex;align-items:center;gap:10px;margin-bottom:6px">'
        f'<span style="background:{badge_color}22;border:1px solid {badge_color};'
        f'color:{badge_color};border-radius:4px;padding:2px 10px;'
        f'font-family:monospace;font-size:.8rem;font-weight:700;letter-spacing:.05em">'
        f'{badge_text}</span>'
        f'<span style="color:#64748b;font-size:.78rem;font-family:monospace">{meta}</span>'
        f'</div>',
        unsafe_allow_html=True,
    )

    if badge_note:
        st.markdown(
            f'<p style="color:#f59e0b;font-size:.8rem;margin:0 0 6px">{badge_note}</p>',
            unsafe_allow_html=True,
        )

    # ── Error message ─────────────────────────────────────────────────
    if sb.error:
        st.markdown(
            f'<div style="background:#1a0505;border:1px solid #7f1d1d;border-radius:4px;'
            f'padding:10px 14px;font-family:monospace;font-size:.82rem;color:#fca5a5;'
            f'margin-bottom:8px">'
            f'<span style="color:#ef4444;font-weight:700">ERROR: </span>{sb.error}'
            f'</div>',
            unsafe_allow_html=True,
        )

    # ── Call log ──────────────────────────────────────────────────────
    if not sb.calls:
        st.markdown(
            '<p style="color:#64748b;font-size:.8rem;font-family:monospace;margin:0">'
            '(no robot API calls made)</p>',
            unsafe_allow_html=True,
        )
        return

    # Color map by method category
    def _call_color(method: str) -> str:
        if method.startswith("<script>"):
            return "#f59e0b"      # amber — saved script call
        if method in ("move_to_pose", "move_joints", "move_incrementally"):
            return "#a78bfa"      # purple — motion
        if method == "gripper":
            return "#00e5ff"      # cyan — gripper
        if "rate_limit" in method:
            return "#60a5fa"      # blue — rate limits
        if method in ("end_step", "get_state", "get_gripper_force", "get_gripper_state"):
            return "#334155"      # very dim — boring boilerplate
        if method == "standby":
            return "#475569"      # dim grey
        return "#94a3b8"          # default muted

    # Collapse consecutive monitoring pairs (end_step + get_state) into a single dim line
    lines_html: list[str] = []
    i = 0
    calls = sb.calls
    while i < len(calls):
        c = calls[i]
        # Detect monitoring triple: end_step followed by get_state
        if (c.method == "end_step"
                and i + 1 < len(calls)
                and calls[i + 1].method in ("get_state", "get_gripper_force", "get_gripper_state")):
            # Count how many consecutive pairs follow
            count = 0
            j = i
            while (j < len(calls) and calls[j].method == "end_step"
                   and j + 1 < len(calls)
                   and calls[j + 1].method in ("get_state", "get_gripper_force", "get_gripper_state")):
                count += 1
                j += 2
            suffix = f" ×{count}" if count > 1 else ""
            lines_html.append(
                f'<div style="color:#1e3a4a;padding:1px 0">'
                f'↺ [monitoring{suffix}]</div>'
            )
            i = j
            continue

        color = _call_color(c.method)
        # Split method from args for two-tone display
        if c.method.startswith("<script>"):
            name_part = c.method.replace("<script> ", "")
            prefix = '<span style="color:#64748b;font-size:.75rem">[script] </span>'
        else:
            name_part = f"robot.{c.method}"
            prefix = ""

        args_html = (
            f'<span style="color:#475569">({c.args_str})</span>'
            if c.args_str else
            f'<span style="color:#475569">()</span>'
        )
        lines_html.append(
            f'<div style="padding:1px 0">'
            f'{prefix}'
            f'<span style="color:{color}">{name_part}</span>'
            f'{args_html}'
            f'</div>'
        )
        i += 1

    console_inner = "\n".join(lines_html)
    st.markdown(
        f'<div style="background:#060610;border:1px solid #1c1c2e;border-radius:6px;'
        f'padding:12px 16px;font-family:\'Courier New\',monospace;font-size:.82rem;'
        f'max-height:380px;overflow-y:auto;line-height:1.6">'
        f'{console_inner}'
        f'</div>',
        unsafe_allow_html=True,
    )

    # Summary below the console
    user_calls = sb.user_calls
    if user_calls:
        st.markdown(
            f'<p style="color:#475569;font-size:.75rem;margin:4px 0 0;font-family:monospace">'
            f'{len(user_calls)} robot action{"s" if len(user_calls) != 1 else ""} · '
            f'{sb.total_call_count - len(user_calls)} infrastructure calls collapsed</p>',
            unsafe_allow_html=True,
        )


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------

col_in, col_out = st.columns(2, gap="large")

# ── LEFT COLUMN ──────────────────────────────────────────────────────────────
with col_in:
    st.subheader("Script editor")
    st.caption("Type a command name and select from the suggestions · **Ctrl+Space** to open manually")

    response = code_editor(
        st.session_state.editor_content,
        lang="text",
        height=[18, 24],
        theme="default",
        completions=_COMPLETIONS,
        response_mode="blur",
        key="ace_editor",
        props={
            "enableBasicAutocompletion": True,
            "enableLiveAutocompletion": True,
            "enableSnippets": False,
        },
        component_props={
            "style": {"height": "420px", "minHeight": "420px"},
        },
    )

    # Update session state when the editor sends a real response (on blur)
    if response.get("type"):
        st.session_state.editor_content = response["text"]

    user_input = st.session_state.editor_content

    run_btn = st.button("Run pipeline", type="primary", use_container_width=True)

# ── RIGHT COLUMN ──────────────────────────────────────────────────────────────
with col_out:
    st.subheader("Output")

    # Run the pipeline when the button is pressed, cache result in session state
    if run_btn:
        if not user_input.strip():
            st.info("Write some commands first.")
            st.stop()

        normalised = normalise(user_input)
        extractor  = get_extractor(model, st.session_state.active_position_set)
        validator  = get_validator()
        serialiser = get_serialiser()

        with st.spinner(f"Running LLM ({model})..."):
            try:
                seq, latency, enumeration = extractor.extract(normalised)
            except Exception as exc:
                st.error(f"**Extraction failed**\n\n```\n{exc}\n```")
                st.stop()

        st.session_state.pipeline_result = {
            "seq":         seq,
            "latency":     latency,
            "enumeration": enumeration,
            "lua":        serialiser.serialise(seq, user_input),
            "val_result": validator.validate(seq),
            "input":      user_input,
        }
        # Clear sandbox result, confidence approval, and self-verify — new run invalidates all
        st.session_state.sandbox_result = None
        st.session_state.sandbox_lua_hash = None
        st.session_state.confidence_approved_hash = None
        st.session_state.self_verify_result = None
        st.session_state.self_verify_hash = None

        # Reset inferred parameters for the new result
        inferred = get_script_library().infer_parameters(seq)
        st.session_state.script_params = [
            {"id": i, "name": p.name, "default": p.default, "field": p.field}
            for i, p in enumerate(inferred)
        ]
        # Prepend to run history (most recent first) and persist to disk
        from datetime import datetime as _dt
        _entry = {
            "timestamp":     _dt.now().strftime("%Y-%m-%d %H:%M:%S"),
            "input":         user_input,
            "command_count": len(seq.commands),
            "latency":       latency,
            "result":        st.session_state.pipeline_result,
        }
        st.session_state.chat_history.insert(0, _entry)

    result = st.session_state.pipeline_result

    if result is None:
        if user_input.strip():
            st.info("Press **Run pipeline** to extract and generate Lua.")
        else:
            st.info("Type commands in the editor, then press **Run pipeline**.")
    else:
        seq         = result["seq"]
        latency     = result["latency"]
        enumeration = result["enumeration"]
        lua         = result["lua"]
        val_result  = result["val_result"]

        st.caption(f"LLM latency: {latency:.2f} s")
        with st.expander("Pass 1 — enumeration (debug)", expanded=False):
            st.text(enumeration)

        if seq.requires_clarification:
            st.warning(f"**Clarification needed:**\n\n{seq.clarification_question}")
        else:
            st.subheader("Extracted commands")
            st.json([c.model_dump() for c in seq.commands], expanded=2)

            for err in (i for i in val_result.issues if not i.is_unit_warning):
                st.error(f"**Validation error:** {err.message}")
            for w in (i for i in val_result.issues if i.is_unit_warning):
                st.warning(f"**Unit warning:** {w.message}")
            if not val_result.issues:
                st.success("Validation passed.")

            # ── Confidence review gate ─────────────────────────────────
            _threshold = get_validator().cfg.confidence_threshold
            _lua_hash  = hash(lua)
            _needs_approval = seq.confidence < _threshold
            _is_approved    = st.session_state.confidence_approved_hash == _lua_hash

            if _needs_approval and not _is_approved:
                st.warning(
                    f"**Operator approval required** — LLM confidence is "
                    f"**{seq.confidence:.0%}**, below the {_threshold:.0%} threshold. "
                    f"Review the extracted commands above, then self-check or approve."
                )
                if st.button("Approve and show Lua", type="primary", use_container_width=True):
                    st.session_state.confidence_approved_hash = _lua_hash
                    st.rerun()
                # Stop here — do not render Lua or sandbox until approved
                st.stop()
            # ── End gate ──────────────────────────────────────────────

            st.subheader("Lua output")
            st.code(lua, language="lua")
            st.caption(
                f"Confidence: {seq.confidence:.2f}  |  "
                f"Commands: {len(seq.commands)}  |  Model: {model}"
            )

            # ── Self-check ────────────────────────────────────────────
            sv = st.session_state.self_verify_result
            sv_hash = st.session_state.self_verify_hash
            if sv_hash != _lua_hash:
                sv = None

            if sv is not None:
                _verdict_colours = {
                    "ok":           "green",
                    "uncertain":    "orange",
                    "likely_wrong": "red",
                }
                _colour = _verdict_colours[sv.verdict]
                st.markdown(
                    f"**Self-check:** "
                    f"<span style='color:{_colour};font-weight:bold'>"
                    f"{sv.verdict_label}</span> "
                    f"<span style='color:#64748b;font-size:0.85em'>"
                    f"({sv.latency_ms:.0f} ms)</span>",
                    unsafe_allow_html=True,
                )
                if sv.error:
                    st.caption(f"Warning: {sv.error}")
                if sv.concerns:
                    for concern in sv.concerns:
                        st.markdown(f"- {concern}")
                else:
                    st.markdown("_No concerns found._")

            if st.button("Run Self-Check", use_container_width=True):
                with st.spinner("Running self-verification..."):
                    sv_result = SelfVerifier().verify(user_input, seq)
                st.session_state.self_verify_result = sv_result
                st.session_state.self_verify_hash   = _lua_hash
                st.rerun()

            # ── Sandbox ───────────────────────────────────────────────
            if st.button("Run Sandbox", use_container_width=True):
                with st.spinner("Executing Lua in sandbox..."):
                    sb = sandbox_run(lua)
                st.session_state.sandbox_result  = sb
                st.session_state.sandbox_lua_hash = hash(lua)

            # Clear sandbox output if the Lua has changed (shouldn't happen mid-session,
            # but guard against stale state from reloaded history entries)
            if st.session_state.sandbox_lua_hash != hash(lua):
                st.session_state.sandbox_result  = None
                st.session_state.sandbox_lua_hash = None

            sb = st.session_state.sandbox_result
            if sb is not None:
                _render_sandbox(sb)

            btn_append, btn_clear = st.columns([2, 1])
            with btn_append:
                if st.button("Append to script", type="primary", use_container_width=True):
                    st.session_state.accumulated_commands.extend(seq.commands)
                    # Params were shown and approved when Run was pressed.
                    # Merge script_params into accumulated_params, deduping by (field, default).
                    existing = {
                        (p["field"], p["default"])
                        for p in st.session_state.accumulated_params
                    }
                    next_id = max(
                        (p["id"] for p in st.session_state.accumulated_params), default=-1
                    ) + 1
                    for i, p in enumerate(st.session_state.script_params):
                        if (p["field"], p["default"]) not in existing:
                            st.session_state.accumulated_params.append({**p, "id": next_id + i})
                            existing.add((p["field"], p["default"]))
                    st.rerun()
            with btn_clear:
                if st.button("Clear script", use_container_width=True):
                    st.session_state.accumulated_commands = []
                    st.session_state.accumulated_params = []
                    st.rerun()

            # Accumulated script preview
            if st.session_state.accumulated_commands:
                st.divider()
                from schema.commands import CommandSequence as CS
                acc_seq = CS(
                    commands=st.session_state.accumulated_commands,
                    confidence=1.0,
                    requires_clarification=False,
                )
                acc_lua = get_serialiser().serialise(acc_seq, "accumulated script")
                n = len(st.session_state.accumulated_commands)
                st.subheader(f"Accumulated script  ({n} block{'s' if n != 1 else ''})")
                st.code(acc_lua, language="lua")

            st.divider()
            with st.expander("Save as script"):
                lib = get_script_library()
                from scripts.script_library import ScriptParameter
                from schema.commands import CommandSequence as CS

                # Use the accumulated sequence if one is being built, otherwise
                # fall back to the most recent single extraction result.
                acc_cmds = st.session_state.accumulated_commands
                if acc_cmds:
                    save_seq = CS(
                        commands=acc_cmds,
                        confidence=1.0,
                        requires_clarification=False,
                    )
                    n = len(acc_cmds)
                    st.caption(
                        f"Saving accumulated script ({n} block{'s' if n != 1 else ''}).  "
                        "Press **Clear script** to start over."
                    )
                    params_list = st.session_state.accumulated_params
                else:
                    save_seq = seq
                    st.caption("Saving last extraction result (no accumulated blocks).")
                    params_list = st.session_state.script_params

                script_name = st.text_input(
                    "Script name", placeholder="e.g. grasp, home_position"
                )
                if params_list:
                    st.caption("Inferred parameters — edit, remove, or keep as needed:")
                    for p in list(params_list):
                        c1, c2, c3 = st.columns([2, 2, 1])
                        with c1:
                            st.text_input("Name", value=p["name"],
                                          key=f"pname_{p['id']}", label_visibility="collapsed")
                        with c2:
                            st.number_input("Default", value=p["default"], format="%g",
                                            key=f"pdefault_{p['id']}", label_visibility="collapsed")
                        with c3:
                            if st.button("Remove", key=f"premove_{p['id']}"):
                                key = "accumulated_params" if acc_cmds else "script_params"
                                setattr(
                                    st.session_state, key,
                                    [q for q in params_list if q["id"] != p["id"]],
                                )
                                st.rerun()
                else:
                    st.caption("No parameters — all values will be hardcoded.")

                if st.button("Save script", type="primary"):
                    if not script_name.strip():
                        st.error("Enter a script name before saving.")
                    else:
                        params = [
                            ScriptParameter(
                                name=st.session_state.get(f"pname_{p['id']}", p["name"]),
                                default=st.session_state.get(f"pdefault_{p['id']}", p["default"]),
                                field=p["field"],
                            )
                            for p in params_list
                        ]
                        json_path, lua_path = lib.save(script_name.strip(), save_seq, params)
                        st.success(
                            f"Script **{script_name}** saved.\n\n"
                            f"- Definition: `{json_path}`\n"
                            f"- Lua function: `{lua_path}`"
                        )
                        st.code(lua_path.read_text(encoding="utf-8"), language="lua")
                        # Clear accumulated state after saving
                        st.session_state.accumulated_commands = []
                        st.session_state.accumulated_params = []

# ── RUN HISTORY ───────────────────────────────────────────────────────────────
st.divider()
_history = st.session_state.chat_history
with st.expander(
    f"Run history  ({len(_history)} entries)" if _history else "Run history",
    expanded=False,
):
    if not _history:
        st.caption("No runs yet — results will appear here after you press Run pipeline.")
    else:
        for _i, _entry in enumerate(_history):
            _col_meta, _col_reload, _col_save = st.columns([5, 1, 1])
            _col_meta.markdown(
                f"**{_entry['timestamp']}** — "
                f"{_entry['command_count']} cmd(s) — "
                f"{_entry['latency']:.2f}s — "
                f"`{_entry['input'][:90]}{'...' if len(_entry['input']) > 90 else ''}`"
            )
            if _col_reload.button("Reload", key=f"hist_reload_{_i}"):
                st.session_state.pipeline_result = _entry["result"]
                st.session_state.editor_content  = _entry["input"]
                _inferred = get_script_library().infer_parameters(_entry["result"]["seq"])
                st.session_state.script_params = [
                    {"id": _j, "name": _p.name, "default": _p.default, "field": _p.field}
                    for _j, _p in enumerate(_inferred)
                ]
                st.rerun()
            if _col_save.button("Save", key=f"hist_save_{_i}"):
                try:
                    _saved_path = get_history_store().save(_entry)
                    st.success(f"Saved to `{_saved_path.name}`")
                except Exception as _e:
                    st.error(str(_e))
