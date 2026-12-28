"""Adding Cormorant, and adding and changing its rules."""

from __future__ import annotations

from html import escape
from typing import Any

import probatio
from homeassistant.components import webhook
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    FlowType,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_NAME, CONF_WEBHOOK_ID
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResultType, section
from homeassistant.helpers import selector
from homeassistant.helpers.network import NoURLAvailableError

from .const import (
    CONF_AFTER,
    CONF_BEFORE,
    CONF_CAMERA,
    CONF_DWELL,
    CONF_GAP,
    CONF_LABEL,
    CONF_PLAYS,
    CONF_QUIET,
    CONF_RECORDING,
    CONF_REST,
    CONF_SENSORS,
    CONF_SERVER,
    CONF_SPEAKERS,
    CONF_VOLUME,
    CONF_WHEN,
    CONF_ZONE,
    DOMAIN,
    RULE,
)
from .handoff import BUTTON_PATH
from .pro import Pro

FROM_THE_APP = (CONF_SERVER, CONF_CAMERA, CONF_ZONE, CONF_LABEL)


def number(low: int, high: int, unit: str | None = None) -> selector.NumberSelector:
    """Choose a whole number."""
    config = selector.NumberSelectorConfig(min=low, max=high)
    if unit:
        config["unit_of_measurement"] = unit
    return selector.NumberSelector(config)


def entities(domains: list[str], **extra: Any) -> selector.EntitySelector:
    """Choose any number of entities."""
    return selector.EntitySelector(
        selector.EntitySelectorConfig(
            multiple=True, filter={"domain": domains, **extra}
        )
    )


SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_NAME): selector.TextSelector(),
        probatio.Required(CONF_SENSORS): entities(
            ["binary_sensor"], device_class="occupancy"
        ),
        probatio.Required(CONF_DWELL, default=3): number(0, 120, "s"),
        probatio.Required(CONF_RECORDING): selector.MediaSelector(
            {"accept": ["audio/*"]}
        ),
        probatio.Required(CONF_SPEAKERS): entities(["media_player"]),
        probatio.Required(CONF_VOLUME, default=40): number(5, 100, "%"),
        probatio.Required(CONF_PLAYS, default=2): number(1, 5),
        probatio.Required(CONF_GAP, default=10): number(2, 120, "s"),
        probatio.Required(CONF_WHEN): section(
            probatio.Schema(
                {
                    probatio.Required(
                        CONF_AFTER, default="00:00:00"
                    ): selector.TimeSelector(),
                    probatio.Required(
                        CONF_BEFORE, default="00:00:00"
                    ): selector.TimeSelector(),
                    probatio.Optional(CONF_QUIET, default=[]): entities(
                        ["binary_sensor", "input_boolean"]
                    ),
                    probatio.Required(CONF_REST, default=60): number(0, 3600, "s"),
                }
            ),
            {"collapsed": True},
        ),
    }
)


class CormorantConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add Cormorant."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """There's nothing to ask: connecting a phone comes next."""
        return self.async_create_entry(
            title="Cormorant", data={CONF_WEBHOOK_ID: webhook.async_generate_id()}
        )

    async def async_on_create_entry(self, result: ConfigFlowResult) -> ConfigFlowResult:
        """Go straight on to connecting a phone, as it's the only step left."""
        code = await self.hass.config_entries.options.async_init(
            result["result"].entry_id
        )
        if code["type"] is FlowResultType.MENU:
            result["next_flow"] = (FlowType.OPTIONS_FLOW, code["flow_id"])
        return result

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> ConnectFlow:
        """Show the code again, for another phone."""
        return ConnectFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Rules are added one at a time."""
        return {RULE: RuleFlow}


DEVICES = ["this_device", "another_device"]


def link_form(pro: Pro) -> dict[str, Any]:
    """Offer to open the app. Raises if there's no address to give it."""
    # Without a target, Home Assistant takes the link for one of its own pages,
    # and its iPhone app wouldn't open it in a browser.
    page = escape(pro.page)
    return {
        "data_schema": probatio.Schema({}),
        "description_placeholders": {
            # The title is what a screen reader says: pictures here lose theirs.
            "open": f'<a href="{page}" target="_blank" title="Open Cormorant">'
            f'<img src="{BUTTON_PATH}"></a>'
        },
    }


def code_form(pro: Pro) -> dict[str, Any]:
    """Show the code to scan. Raises if there's no address to put in it."""
    return {
        "data_schema": probatio.Schema(
            {
                probatio.Optional("code"): selector.QrCodeSelector(
                    selector.QrCodeSelectorConfig(
                        data=pro.link,
                        scale=5,
                        error_correction_level=selector.QrErrorCorrectionLevel.MEDIUM,
                    )
                )
            }
        )
    }


FORMS = {"this_device": link_form, "another_device": code_form}


class ConnectFlow(OptionsFlow):
    """Connect a phone, whether or not there's one already."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which one, as a phone can't scan its own screen."""
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        return self.async_show_menu(step_id="init", menu_options=DEVICES)

    async def async_step_this_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer to open the app."""
        return self._show("this_device", user_input)

    async def async_step_another_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the code until it's closed."""
        return self._show("another_device", user_input)

    @callback
    def _show(self, step: str, user_input: dict[str, Any] | None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=dict(self.config_entry.options))
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        try:
            form = FORMS[step](self.config_entry.runtime_data.pro)
        except NoURLAvailableError:
            return self.async_abort(reason="no_address")
        return self.async_show_form(step_id=step, **form)


class RuleFlow(ConfigSubentryFlow):
    """Add or change a rule."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add a rule, once a phone with Pro is connected."""
        entry = self._get_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        if not entry.runtime_data.pro.is_active:
            return await self.async_step_connect()
        return self._form("user", user_input, None)

    async def async_step_connect(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Ask which phone has Pro."""
        return self.async_show_menu(step_id="connect", menu_options=DEVICES)

    async def async_step_this_device(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Offer to open the app."""
        return self._connect("this_device", user_input)

    async def async_step_another_device(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Show the code to scan with the phone."""
        return self._connect("another_device", user_input)

    @callback
    def _connect(
        self, step: str, user_input: dict[str, Any] | None
    ) -> SubentryFlowResult:
        entry = self._get_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        pro = entry.runtime_data.pro
        if user_input is not None and pro.is_active:
            return self._form("user", None, None)
        try:
            form = FORMS[step](pro)
        except NoURLAvailableError:
            return self.async_abort(reason="no_address")
        return self.async_show_form(
            step_id=step,
            errors={"base": "not_connected"} if user_input is not None else {},
            **form,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change a rule."""
        rule = self._get_reconfigure_subentry()
        return self._form(
            "reconfigure", user_input, {CONF_NAME: rule.title, **rule.data}
        )

    @callback
    def _form(
        self,
        step: str,
        user_input: dict[str, Any] | None,
        current: dict[str, Any] | None,
    ) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            for key in (CONF_SENSORS, CONF_SPEAKERS):
                if not user_input[key]:
                    errors[key] = "choose_one"
            if not errors:
                # What the app keeps with a rule isn't on this form. It holds
                # for as long as the rule watches the same thing.
                kept = {}
                if current and current[CONF_SENSORS] == user_input[CONF_SENSORS]:
                    kept = {k: current[k] for k in FROM_THE_APP if k in current}
                data = {**kept, **user_input}
                title = data.pop(CONF_NAME)
                if current is None:
                    return self.async_create_entry(title=title, data=data)
                return self.async_update_and_abort(
                    self._get_entry(),
                    self._get_reconfigure_subentry(),
                    title=title,
                    data=data,
                )
        return self.async_show_form(
            step_id=step,
            data_schema=self.add_suggested_values_to_schema(
                SCHEMA, user_input or current or {}
            ),
            errors=errors,
        )
