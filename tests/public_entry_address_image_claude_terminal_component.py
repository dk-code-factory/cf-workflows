"""Complete generated-Claude address boundary; the MODEL transport is scripted Codex."""
from tests.public_entry_address_image_component import AddressImageCodexTerminal


class AddressImageClaudeTerminal(AddressImageCodexTerminal):
    """Preserve the original three-role terminal path and select its Claude package."""
    host_target = 'claude'
