# Walking data across the UK

Survey done 2026-12-12 from a cloud session. "Checked" means a request was made and the result is noted. "Found" means it was located through search or a catalogue but not downloaded.

## Summary by nation

| Nation | Rights of way / paths | Coast | Access land | Elevation |
|---|---|---|---|---|
| England | 149 authorities (England and Wales together) open via rowmaps, OGL. Checked: East Sussex, Brighton and Hove | England Coast Path route and coastal margin, Natural England. Checked | CRoW Access Layer, Natural England. Checked | EA LIDAR DTM 1 m, ~99% of England. Rate limited (429) |
| Wales | Most Welsh authorities are in the rowmaps 149. Some also on DataMapWales | Wales Coast Path, NRW, OGL, 25 features over WFS. Checked. Pembrokeshire Coast Path is held by the national park, not in this layer | NRW Open Country on DataMapWales. Found | NRW LIDAR on DataMapWales. Not checked |
| Scotland | No rights of way register. Core Paths - Scotland (all 34 access authorities), Improvement Service via Spatial Hub, open licence, updated 10/11/2026. Needs a free account or auth key to download | No national coast path dataset. Use OSM route relations | Scotland has general right of access, so every path counts | OS Terrain 50; Scottish LiDAR is partial |
| Northern Ireland | Very little. Mid Ulster PROW (updated 2026-09-24) and Causeway Coast and Glens PROW, both OGL via OpenDataNI. Walk NI routes for Causeway Coast and Glens only | None found | None found | OS Terrain 50 does not cover NI. OSNI has its own DTM. Not checked |

OSM is the base graph everywhere and is the only source with UK-wide coverage of paths, pavements and POIs. Everything above only adds flags (right of way, coast, access land, trail) on top of it.

## England and Wales rights of way (rowmaps)

rowmaps.com gathers each authority's open data and republishes it as GeoJSON, KML, GPX and CSV, all in one format. Each file carries its own attribution text and says it is released under OGL. File URL pattern: `https://www.rowmaps.com/jsons/<CODE>/mutated.zip`.

Path type codes in the Description field: Fo footpath, Br bridleway, Re restricted byway, BO byway open to all traffic.

Risk: rowmaps is run by one volunteer. Release assets should keep a copy of every raw download so a build can be repeated if the site goes away, and each region config also records the authority's own upstream URL.

Authorities with data (149, code in brackets): Barking and Dagenham (BD), Barnsley (BL), Bath and North East Somerset (BS), Bedford (BF), Bexley (BX), Birmingham (BI), Blackburn with Darwen (BB), Blackpool (BP), Blaenau Gwent (BG), Bolton (BO), Bournemouth, Christchurch and Poole (B2), Bracknell Forest (BC), Bradford (BA), Brecon Beacons National Park (B1), Bridgend (BE), Bromley (BR), Buckinghamshire (BM), Bury (BY), Caerphilly (CF), Calderdale (CA), Cambridgeshire (CB), Cardiff (CD), Carmarthenshire (CT), Central Bedfordshire (BK), Ceredigion (CE), Cheshire East (CH), Cheshire West and Chester (CC), City of Brighton and Hove (BH), City of Bristol (BZ), City of Derby (DB), City of Kingston upon Hull (KH), City of Leicester (LC), City of Nottingham (NG), City of Peterborough (PE), City of Plymouth (PY), City of Portsmouth (PO), City of Southampton (SO), City of Wolverhampton (WH), Conwy (CW), Cornwall (CN), Coventry (CV), Cumbria (CU), Darlington (DL), Denbighshire (DE), Derbyshire (DY), Devon (DN), Doncaster (DR), Dorset (DT), Dudley (DZ), Durham (DU), Ealing (EG), East Riding of Yorkshire (EY), East Sussex (ES), Essex (EX), Flintshire (FL), Gateshead (GH), Gloucestershire (GR), Gwynedd (GY), Halton (HA), Hampshire (HP), Haringey (HG), Herefordshire (HE), Hertfordshire (HD), Hillingdon (HI), Hounslow (HS), Isle of Anglesey (IA), Isle of Wight (IW), Kent (KT), Kingston upon Thames (KG), Kirklees (KL), Knowsley (KN), Lake District National Park (L1), Lancashire (LA), Leeds (LD), Leicestershire (LT), Lincolnshire (LL), Liverpool (LP), Manchester (MA), Medway (ME), Merthyr Tydfil (MT), Middlesbrough (MB), Milton Keynes (MK), Monmouthshire (MM), Neath Port Talbot (NP), Newcastle upon Tyne (NW), Newport (NE), Norfolk (NK), North East Lincolnshire (NC), North Lincolnshire (NI), North Northamptonshire (N2), North Somerset (NS), North Yorkshire (NY), Northumberland (ND), Nottinghamshire (NT), Oldham (OH), Oxfordshire (ON), Pembrokeshire (PB), Powys (PW), Reading (RG), Redbridge (RB), Redcar and Cleveland (RC), Rhondda Cynon Taff (RH), Rochdale (RD), Rotherham (RO), Rutland (RL), Salford (SC), Sandwell (SA), Sefton (SE), Sheffield (SP), Shropshire (SH), Slough (YT), Solihull (SQ), Somerset (ST), South Gloucestershire (SG), South Tyneside (SY), St Helens (SN), Staffordshire (SF), Stockport (YY), Stockton on Tees (SM), Suffolk (SK), Sunderland (SV), Surrey (SU), Sutton (SZ), Swansea (SS), Swindon (SD), Tameside (TS), Telford and Wrekin (WP), Thurrock (TU), Torbay (TB), Torfaen (TF), Trafford (TR), Vale of Glamorgan (VG), Wakefield (WE), Walsall (WA), Waltham Forest (WF), Warrington (WG), Warwickshire (WK), West Berkshire (WB), West Northamptonshire (N3), West Sussex (WS), Westmorland and Furness (W1), Wigan (WN), Wiltshire (WT), Windsor and Maidenhead (WC), Wirral (WR), Wokingham (WJ), Worcestershire (WO), Wrexham (WX), York (YK).

Authorities with no open data (16): Barnet, Brent, Croydon, Enfield, Hackney, Harrow, Hartlepool, Havering, Isles of Scilly, Luton, Merton, Newham, North Tyneside, Richmond upon Thames, Stoke-on-Trent, Southend-on-Sea. Inner London boroughs and the City of London have no definitive map at all. In these areas OSM `designation=public_footpath` tags are the only fallback.

## National sources (England)

All on Natural England's ArcGIS server, `https://services.arcgis.com/JJzESW51TqeY9uat/arcgis/rest/services/<name>/FeatureServer/0`, OGL:

- `National_Trails_England`: 14 trails. The England Coast Path is not in it.
- `England_Coast_Path_Route`: approved stretches. A Status field gives the type of path underneath (footpath, pavement, cycle track, "Not an existing walked route").
- `England_Coast_Path_Coastal_Margin`: polygons. Legal access land along the coast.
- `CRoW_Act_2000_Access_Layer`: open country and registered common land.

## Elevation

- England: EA LIDAR Composite DTM 1 m (2022), OGL. WCS at `environment.data.gov.uk/spatialdata/lidar-composite-digital-terrain-model-dtm-1m/wcs` answered GetCapabilities but returned 429 on GetCoverage straight away. Builds should use the 5 km tile downloads. 1 m is more than a walking app needs; resample to 5 m in the pipeline to keep it fast.
- Great Britain fallback: OS Terrain 50, one 162 MB download for the whole of GB.

## Not reachable from the cloud session

- download.geofabrik.de: TLS reset every time. Needs checking from a normal network.
- www.eastsussex.gov.uk: incomplete certificate chain. Worked around with rowmaps.
- OpenDataNI API: returns its own 403. Used the data.gov.uk catalogue instead.
