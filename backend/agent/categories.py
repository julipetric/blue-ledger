"""What the assistant sends to the model, by category of data.

The consent screen and the descriptions in the activity record come from this module, so
what a person agrees to and what is later recorded name the same categories.

`CONSENT_VERSION` identifies the text of the consent screen. The assistant can be turned on
only with the current version, so a changed text is agreed to again.
"""

CONSENT_VERSION = 1
