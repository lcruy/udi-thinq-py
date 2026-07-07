#!/usr/bin/env python3
"""
LG ThinQ + webOS TV Node Server for UDI eisy / Polyglot v3 (Python)

Architecture (udi_interface API):
  - udi_interface.Interface: MQTT bridge to PG3x
  - udi_interface.Node:      base class; class attrs `id`, `drivers`, `commands`
  - polyglot.subscribe(...): lifecycle events (CUSTOMPARAMS, POLL, STOP, ...)
  - polyglot.addNode(node):  registers a node instance with ISY

The controller node subscribes to CUSTOMPARAMS / POLL / STOP itself (see
nodes/lg_thinq_controller.py), so this entry point only has to construct it
and hand udi_interface the list of node classes for command dispatch.
"""

import sys

import udi_interface

from nodes.lg_thinq_controller import LGThinQController
from nodes.lg_air_conditioner import LGAirConditioner, LGAirConditionerCoolOnly
from nodes.lg_appliances import (LGAirPurifier, LGDishwasher, LGDryer,
                                 LGGeneric, LGRefrigerator, LGWasher)
from nodes.lg_tv_node import LGTVNode

LOGGER = udi_interface.LOGGER

VERSION = '3.0.0'


if __name__ == '__main__':
    try:
        polyglot = udi_interface.Interface([
            LGThinQController,
            LGAirConditioner,
            LGAirConditionerCoolOnly,
            LGWasher,
            LGDryer,
            LGRefrigerator,
            LGDishwasher,
            LGAirPurifier,
            LGGeneric,
            LGTVNode,
        ])
        LOGGER.info('LG ThinQ Node Server v%s starting...', VERSION)
        polyglot.start(VERSION)

        # Sync the profile files (nodedefs / editors / nls) to ISY if changed
        polyglot.updateProfile()
        polyglot.setCustomParamsDoc()

        # The controller subscribes to CUSTOMPARAMS, POLL and STOP in its
        # constructor and calls polyglot.ready() + addNode(self).
        LGThinQController(polyglot, 'controller', 'controller', 'LG ThinQ')

        # Just sit and wait for events
        polyglot.runForever()
    except (KeyboardInterrupt, SystemExit):
        LOGGER.warning('Received interrupt or exit...')
        sys.exit(0)
