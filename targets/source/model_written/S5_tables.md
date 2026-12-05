# Table readers for a weather-station network

A program reads three text tables that are embedded in it as string constants, loads them into typed records through readers that name the columns they need, and answers fixed queries.

## Format

Comma-separated lines. The first line is the header with the column names. Fields have no quotes and no embedded commas. Leading and trailing spaces around a field are removed. Empty lines are ignored. Columns may appear in any order; a reader finds its columns by header name. Columns a reader does not know are ignored. If a column the reader requires is missing from the header, the whole table fails to load (zero rows).

A data row is rejected (skipped and counted) if it has a different number of fields than the header, or if any required field fails to convert. Integer fields: optional `-` and decimal digits only, and within the stated range. Text fields: non-empty.

## Readers

Each reader declares, for every field of its record: the column name, whether it is required, the converter (integer with range, or text), and where the converted value goes in the record. Write the readers as tables of such declarations interpreted by one generic loading routine, not as hand-written parsing per table.

- **regions**: `code` (text, required), `name` (text, required).
- **stations**: `id` (integer 1..9999, required), `name` (text, required), `region` (text, required), `elevation` (integer -500..9000, required), `opened` (integer 1900..2100, optional; if the column is absent or the field is empty the value is 0; if present and invalid the row is rejected).
- **readings**: `station` (integer 1..9999, required), `day` (integer 1..366, required), `temp` (integer -900..600, tenths of °C, required), `rain` (integer 0..5000, tenths of mm, required), `wind` (integer 0..400, km/h, required).

## Data

regions:
```
code,name
ALP,Alpine
COA,Coast
VAL,Valley
```

stations:
```
id,region,name,elevation,opened,operator
1,ALP,Gletscherblick,2450,1987,MeteoNet
2,ALP,Passhoehe,1980,,MeteoNet
3,COA,Leuchtturm,12,1954,Harbour
4,COA,Duenen,-3,2001,Harbour
5,VAL,Obstgarten,320,1999,Agri
6,VAL,Auwald,295,abc,Agri
7,VAL,Weinberg,410,2010
8,MTN,Hochmoor,1500,1990,MeteoNet
```

readings:
```
day, station, wind, temp, rain
1, 1, 35, -82, 0
1, 2, 50, -41, 12
1, 3, 22, 61, 40
1, 4, 18, 70, 35
1, 5, 5, 25, 0
2, 1, 80, -120, 55
2, 2, 64, -77, 31
2, 3, 41, 48, 120
2, 4, 39, 52, 98
2, 5, 7, 12, 3
3, 1, 12, -60, 0
3, 2, 9, -30, 0
3, 3, 15, 75, 0
3, 4, 14, 80, 0
3, 5, 3, 41, 0
3, 9, 10, 10, 10
4, 1, 401, -50, 0
4, 2, 20, -25, 4
4, 3, 30, 66, 7
4, 5, 6, 38, 2
4, 4, 28
5, 1, 25, -44, 15
5, 3, 26, 59, 22
5, 4, 24, 63, 18
5, 5, 4, 33, 1
```

## Queries and output

Print in this order:

1. For each table in the order regions, stations, readings: `RESULT load <table> rows=<accepted> rejected=<rejected>`.
2. Station details, by ascending id, for every accepted station: `RESULT station <id> <name> region=<region code> elev=<elevation> opened=<opened>`.
3. Readings are joined to stations by station id; a reading whose station is not an accepted station is called an orphan. Print `RESULT orphans <count>`.
4. For each region in the order of the regions table: over the non-orphan readings of stations in that region, `RESULT region <code> <name> readings=<n> mean_temp=<t> total_rain=<r> max_wind=<w>`, where mean_temp is the sum of temp divided by n (integer division), total_rain is the sum of rain, max_wind the maximum wind. If n is 0, print `RESULT region <code> <name> readings=0`. Stations whose region code is not in the regions table are counted in a final line `RESULT region ? unknown stations=<count of such accepted stations>`.
5. Per day, ascending, for every day that has non-orphan readings: `RESULT day <day> stations=<n> coldest=<station name> wettest=<station name>`, where coldest has the lowest temp and wettest the highest rain; ties go to the lower station id; if the highest rain of the day is 0, wettest is `-`.
6. Elevation bands over accepted stations: `RESULT band low=<count with elevation < 500> mid=<500..1999> high=<>= 2000>`.
7. `RESULT checksum <FNV-1a over the bytes of all RESULT lines printed before this one, each including its trailing \n, 8 hex>`.
