"""Resilient Google Meet DOM selectors with ordered fallbacks.

Google Meet updates obfuscated class names frequently, so selectors target
accessible ARIA labels, roles, data attributes, and visible button text first.
"""

from __future__ import annotations

# Pre-join overlays or permission prompts that can block media toggles
DISMISS_OVERLAY_SELECTORS: tuple[str, ...] = (
    'button:has-text("Got it")',
    'button:has-text("Dismiss")',
    'button:has-text("Continue without microphone and camera")',
    'button:has-text("Continue without microphone")',
    'button:has-text("Continue without camera")',
)

# Microphone mute controls (visible when mic is currently ON)
MIC_OFF_SELECTORS: tuple[str, ...] = (
    'button[aria-label*="Turn off microphone" i]',
    '[role="button"][aria-label*="Turn off microphone" i]',
    '[data-is-muted="false"][aria-label*="microphone" i]',
)

MIC_MUTED_INDICATORS: tuple[str, ...] = (
    'button[aria-label*="Turn on microphone" i]',
    '[role="button"][aria-label*="Turn on microphone" i]',
    '[data-is-muted="true"][aria-label*="microphone" i]',
)

# Camera off controls (visible when camera is currently ON)
CAM_OFF_SELECTORS: tuple[str, ...] = (
    'button[aria-label*="Turn off camera" i]',
    '[role="button"][aria-label*="Turn off camera" i]',
    '[data-is-muted="false"][aria-label*="camera" i]',
)

CAM_OFF_INDICATORS: tuple[str, ...] = (
    'button[aria-label*="Turn on camera" i]',
    '[role="button"][aria-label*="Turn on camera" i]',
    '[data-is-muted="true"][aria-label*="camera" i]',
)

# Primary join triggers across personal, Workspace, and multi-device flows
JOIN_BUTTON_SELECTORS: tuple[str, ...] = (
    'button:has-text("Join now")',
    'button:has-text("Ask to join")',
    'button:has-text("Switch here")',
    'button[data-promo-anchor-id="join-button"]',
    'span:text-is("Join now")',
    'span:text-is("Ask to join")',
)

# In-call presence & graceful disconnect controls
LEAVE_BUTTON_SELECTORS: tuple[str, ...] = (
    'button[aria-label*="Leave call" i]',
    '[role="button"][aria-label*="Leave call" i]',
)

# Live captions toggle
CAPTIONS_ON_SELECTORS: tuple[str, ...] = (
    'button[aria-label*="Turn on captions" i]',
    '[role="button"][aria-label*="Turn on captions" i]',
)

CAPTIONS_ACTIVE_INDICATORS: tuple[str, ...] = (
    'button[aria-label*="Turn off captions" i]',
    '[role="button"][aria-label*="Turn off captions" i]',
)

# Participant counter badge on bottom toolbar
PARTICIPANT_COUNT_SELECTORS: tuple[str, ...] = (
    'button[aria-label*="Show everyone" i] .uGOf1d',
    'button[aria-label*="People" i] .uGOf1d',
    '.uGOf1d',
)

# Text markers that indicate the session has ended or the bot was removed
CALL_ENDED_TEXTS: tuple[str, ...] = (
    "You left the meeting",
    "Return to home screen",
    "The meeting has ended",
    "You've been removed from the meeting",
    "You can't join this video call",
)

# Auth wall indicator when persistent profile has expired or was never initialized
SIGN_IN_INDICATORS: tuple[str, ...] = (
    'input[type="email"]#identifierId',
    'a:has-text("Sign in")',
)
