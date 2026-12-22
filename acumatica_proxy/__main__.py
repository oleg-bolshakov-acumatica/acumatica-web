import asyncio
import logging
import sys

from acumatica_contract.config import Config, parse_config

from .browser import Browsers
from .diagnostics import Diagnostics
from .evidence import Evidence
from .grid import Grid
from .modern import Modern
from .server import Application, LocalServer, REQUESTS
from .shell_context import ShellContext
from .sites import Sites
from .training import Training


async def _async(value):
    return value


async def run(path):
    config = Config(path)
    level = config.data.get("request_log", "normal")
    if not isinstance(level, str) or level not in {"off", "normal", "debug"}:
        raise ValueError("request_log must be off, normal, or debug.")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    REQUESTS.setLevel({"off": logging.CRITICAL + 1, "normal": logging.INFO, "debug": logging.DEBUG}[level])
    browsers = Browsers(config)
    sites = Sites(browsers, config)
    training = Training(sites, config)
    modern = Modern(sites, config)
    shell = ShellContext(modern)
    grids = Grid(modern, config.data.get("grid_key_aliases"), config.data.get("filter_operator_labels"))
    diagnostics = Diagnostics(modern)
    operations = {"list_sites": sites.list_sites, "open_site": sites.open_site,
                  "get_site_info": sites.get_site_info, "sign_in_demo": training.sign_in_demo,
                  "inspect_shell": shell.inspect_shell, "set_business_date": shell.set_business_date,
                  "select_organization": shell.select_organization,
                  "find_screen": sites.find_screen, "get_screen_help": sites.get_screen_help,
                  "open_screen": modern.open_screen, "inspect_screen": modern.inspect_screen,
                  "select_tab": modern.select_tab,
                  "invoke_action": modern.invoke_action,
                  "get_operation_status": diagnostics.get_operation_status, "read_trace": diagnostics.read_trace,
                  "read_grid": grids.read_grid, "filter_grid": grids.filter_grid, "open_record": grids.open_record,
                  "set_grid_cell": grids.set_grid_cell,
                  "new_record": modern.new_record, "set_field": modern.set_field, "open_lookup": modern.open_lookup,
                  "select_lookup": modern.select_lookup, "save_record": modern.save_record,
                  "wait_for": modern.wait_for, "diagnose_screen": diagnostics.diagnose_screen,
                  "read_record": grids.read_record, "set_tab_mode": modern.set_tab_mode,
                  "read_visible": modern.read_visible, "press_control": modern.press_control}
    evidence = Evidence()
    operations["get_evidence"] = lambda tab_id=None, limit=30: _async(evidence.read(tab_id, limit))
    if type(config.data.get("include_metrics", False)) is not bool:
        raise ValueError("include_metrics must be a boolean.")
    application = Application(operations, browsers.status, include_metrics=config.data.get("include_metrics", False),
                              evidence=evidence)
    with LocalServer(config.port, config.token(), application, asyncio.get_running_loop()) as server:
        print(f"Acumatica Site MCP backend listening on 127.0.0.1:{config.port}", file=sys.stderr, flush=True)
        try:
            await asyncio.to_thread(server.serve_forever)
        finally:
            await asyncio.to_thread(server.shutdown)
            await browsers.close()


if __name__ == "__main__":
    config_path = parse_config("Run the standalone Acumatica Site MCP backend.")
    try:
        asyncio.run(run(config_path))
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError) as error:
        print(f"Backend startup failed: {error}", file=sys.stderr)
        sys.exit(1)
