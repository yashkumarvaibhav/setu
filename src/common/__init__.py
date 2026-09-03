"""The source contract — the four `§4.7` wrapper operations as shared, typed models.

Every wrapper and the mediator import these and nothing else of each other. Defining the
contract before any wrapper exists is what stops five wrappers inventing five shapes and
forcing every later component to special-case each one.

Nothing here has behaviour beyond validation. Rendering a canonical plate back into a
source's own spelling is `§11.1` (`SETU-0031`); each source's actual descriptor is that
source's wrapper (`SETU-0013`..`SETU-0018`). This package only says what those things
have to look like.
"""
