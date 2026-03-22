"""
Monaco-based robot-script editor as a Streamlit custom component.

Usage::

    from ui.editor_component import robot_script_editor

    text = robot_script_editor(value="Move to x 0.0 y 0.0 z 0.0.", height=400, key="editor")
"""
from __future__ import annotations

import os
import streamlit.components.v1 as components

_FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "frontend")

# In development you can set DEV_MODE=1 to hot-reload from a local server.
# In production the component is served from the bundled frontend directory.
_DEV_MODE = os.environ.get("ROBOT_EDITOR_DEV") == "1"

if _DEV_MODE:
    _component_func = components.declare_component(
        "robot_script_editor",
        url="http://localhost:3000",
    )
else:
    _component_func = components.declare_component(
        "robot_script_editor",
        path=_FRONTEND_DIR,
    )


def robot_script_editor(
    value: str = "",
    height: int = 400,
    key: str | None = None,
) -> str:
    """
    Render a Monaco editor pre-configured for the ChatToLua DSL.

    Parameters
    ----------
    value:
        Initial text content shown in the editor.
    height:
        Editor height in pixels.
    key:
        Streamlit component key (use a stable key to preserve content
        across re-runs without resetting to `value`).

    Returns
    -------
    str
        The current text in the editor, or ``value`` if the user hasn't
        typed anything yet.
    """
    # `value` is sent as an arg on every render (the JS side only uses it
    # on the very first render via the _initialized guard).
    # `default` is what Streamlit returns before any componentValue is set.
    result = _component_func(value=value, height=height, key=key, default=value)
    # result is None only before the component sends its first message;
    # after that it is whatever the user has typed.
    return result if result is not None else value
