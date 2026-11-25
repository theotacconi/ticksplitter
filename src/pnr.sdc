# Place-and-route constraints: LibreLane's generic ones at CLOCK_PERIOD, and the delay lines'.
source $::env(SCRIPTS_DIR)/base.sdc
source [file join [file dirname [info script]] tick.sdc]
