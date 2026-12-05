# Greenhouse climate controller simulation

Simulate the devices of a greenhouse with two climate zones for 48 ticks.

## Zones

| Zone | Start temperature | Start humidity | Temperature setpoint | Humidity setpoint | Heater power |
|---|---|---|---|---|---|
| North | 150 | 400 | 220 | 650 | 12 |
| South | 260 | 700 | 240 | 600 | 8 |

Temperature is in tenths of a degree Celsius, humidity in per mille; both are integers. Humidity is clamped to 0..1000 after every change; temperature is not clamped. Each zone also keeps a cumulative energy counter, starting at 0.

## Devices

Each zone has these seven devices, created in this order: thermometer, hygrometer, heater, mister, vent, thermostat, humidistat. All North devices are created before all South devices. Device ids are assigned in creation order starting at 1 (North 1..7, South 8..14). Every actuator starts switched off (a vent starts closed).

- Thermometer (a sensor): takes one reading of its zone's temperature per tick.
- Hygrometer (a sensor): takes one reading of its zone's humidity per tick.
- Heater (an actuator): while on, adds its zone's heater power to the zone temperature and consumes energy equal to that power.
- Mister (an actuator): while on, adds 15 to humidity, subtracts 1 from temperature, consumes 2.
- Vent (an actuator): while open, subtracts 4 from temperature and 10 from humidity, consumes 1.
- Thermostat (a controller; a controller is both a sensor and an actuator-driver): controls the heater and the vent of its zone. Reading the zone temperature T against the setpoint S: if T < S - 10 then heater on and vent closed; else if T > S + 10 then heater off and vent open; else heater off and vent closed.
- Humidistat (a controller): controls the mister of its zone. Reading humidity H against setpoint S: if H < S - 30 then mister on; else mister off.

## One tick (t = 0 .. 47)

1. Drift: outside temperature is `O = 100 + (t % 12) * 10`. For each zone (North, then South): `temp += (O - temp) / 20` and then `hum += (500 - hum) / 25`, both with integer division.
2. Controllers, in id order, read their zone and set the states of their actuators.
3. Actuators, in id order: if on (open), apply their effect to their zone and add their consumption to the zone's energy counter.
4. Sensors, in id order, take their reading.

Bookkeeping per device:
- sensor: number of readings taken;
- actuator: number of ticks in which it was on during step 3;
- controller: number of ticks in which it changed the on/off state of at least one of its actuators in step 2.

## Output

After the ticks t = 11, 23, 35 and 47, for North and then South:

`RESULT tick <t+1> <Zone> T=<temp> H=<hum> E=<energy>`

At the end, one line per device in id order:

`RESULT device <id> <kind> <Zone> count=<n>`

where `<kind>` is one of `thermometer hygrometer heater mister vent thermostat humidistat` and `<n>` is the bookkeeping number above.

## Structure required

- One abstract base for all devices, with pure virtual functions for the per-tick behaviour and for producing the kind text, and a virtual destructor.
- Two abstract intermediate roles below it, one for sensing and one for driving actuators; controllers derive from both roles (multiple inheritance). Resolve the diamond as you see fit.
- At least one class template in the device code.
- All devices live in one container of owning smart pointers to the base type; the four tick phases are dispatched through virtual calls, not through switches on a type code.
