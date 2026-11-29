-- UI.lua : the AHOracle window.
--
--   Scan      scan the AH you're at, see how fresh each faction's data is
--   Prices    search any item: market value, min buyout, 7-day average, sold
--   Recipes   recipes you've recorded, priced: craft cost vs. selling price
--   Settings  toggles and data info
--
-- Stock Blizzard templates throughout so it looks like part of the game.

local A = _G.AHOracle

local W, H = 620, 480
local ROWS, ROW_H = 15, 18
local FACTIONS = { "Alliance", "Horde", "Neutral" }
local AH_CUT = { Alliance = 0.05, Horde = 0.05, Neutral = 0.15 }

local frame
local panels, tabButtons = {}, {}
local current = "scan"
local view = { faction = nil, profession = "All" }   -- shared by Prices and Recipes

local function Money(c) return (c and c > 0) and A.FormatMoney(c) or "|cff666666-|r" end

local function Label(parent, template, text)
    local fs = parent:CreateFontString(nil, "OVERLAY", template or "GameFontHighlight")
    fs:SetJustifyH("LEFT")
    if text then fs:SetText(text) end
    return fs
end

local function Button(parent, text, w, h, onClick)
    local b = CreateFrame("Button", nil, parent, "UIPanelButtonTemplate")
    b:SetSize(w, h or 22)
    b:SetText(text)
    b:SetScript("OnClick", onClick)
    return b
end

local function Check(parent, text, get, set)
    local c = CreateFrame("CheckButton", nil, parent, "InterfaceOptionsCheckButtonTemplate")
    c.Text:SetText(text)
    c:SetScript("OnClick", function(self) set(self:GetChecked() and true or false) end)
    c.Sync = function(self) self:SetChecked(get()) end
    return c
end

local function ItemInfo(id)
    local name, link, quality = GetItemInfo(id)
    if not name then return nil, "item:" .. id, 1 end
    return name, link, quality or 1
end

local function ColoredName(id)
    local name, _, quality = ItemInfo(id)
    if not name then return "|cff888888Item " .. id .. "|r" end
    local _, _, _, hex = GetItemQualityColor(quality)
    return "|c" .. (hex or "ffffffff") .. name .. "|r"
end

local function AtAuctionHouse()
    return A.atAuctionHouse and true or false
end

local function ViewFaction()
    return view.faction or A:PriceFaction() or "Horde"
end

-- Unit price used for costing: market value, else the day's lowest buyout.
local function UnitPrice(id, faction)
    local p = A:GetItemPrices(id, faction)
    if p and p.market > 0 then return p.market end
    if p and p.min > 0 then return p.min end
    return nil
end

local function VendorPrice(id)
    local v = _G.AHOracleData and _G.AHOracleData.vendor and _G.AHOracleData.vendor[id]
    return (v and v > 0) and v or nil
end

-- -------------------------------------------------------------------------
-- A paged, sortable list (header row + ROWS rows + pager)
-- -------------------------------------------------------------------------
-- columns = { { label, width, justify, text = fn(item), sort = fn(item) }, ... }
local function CreateList(parent, columns, opts)
    local list = { data = {}, page = 1, sortCol = opts.sortCol, sortDir = opts.sortDir or -1 }
    local top = opts.top or 0

    local x = 4
    for i, col in ipairs(columns) do
        local h = CreateFrame("Button", nil, parent)
        h:SetSize(col.width, 18)
        h:SetPoint("TOPLEFT", x, top)
        local fs = Label(h, "GameFontNormalSmall", col.label)
        fs:SetAllPoints(); fs:SetJustifyH(col.justify or "LEFT")
        h:SetHighlightTexture("Interface\\QuestFrame\\UI-QuestTitleHighlight", "ADD")
        if col.sort then
            h:SetScript("OnClick", function()
                if list.sortCol == i then list.sortDir = -list.sortDir
                else list.sortCol, list.sortDir = i, (i == 1 and 1 or -1) end
                list:Refresh()
            end)
        end
        col.x = x
        x = x + col.width + 6
    end

    list.rows = {}
    for r = 1, ROWS do
        local row = CreateFrame("Button", nil, parent)
        row:SetSize(x - 4, ROW_H)
        row:SetPoint("TOPLEFT", 0, top - 20 - (r - 1) * ROW_H)
        row:SetHighlightTexture("Interface\\QuestFrame\\UI-QuestTitleHighlight", "ADD")
        if r % 2 == 0 then
            local bg = row:CreateTexture(nil, "BACKGROUND")
            bg:SetAllPoints(); bg:SetColorTexture(1, 1, 1, 0.03)
        end
        row.cells = {}
        for i, col in ipairs(columns) do
            local fs = Label(row, "GameFontHighlightSmall")
            fs:SetPoint("LEFT", col.x, 0)
            fs:SetWidth(col.width); fs:SetJustifyH(col.justify or "LEFT")
            fs:SetWordWrap(false)
            row.cells[i] = fs
        end
        row:SetScript("OnEnter", function(self) if self.item and opts.onEnter then opts.onEnter(self, self.item) end end)
        row:SetScript("OnLeave", function() GameTooltip:Hide() end)
        row:SetScript("OnClick", function(self) if self.item and opts.onClick then opts.onClick(self.item) end end)
        list.rows[r] = row
    end

    local pagerY = top - 24 - ROWS * ROW_H
    list.empty = Label(parent, "GameFontDisableSmall")
    list.empty:SetPoint("TOPLEFT", 8, top - 26)
    list.empty:SetWidth(x - 16)
    list.prev = Button(parent, "<", 28, 20, function() list.page = list.page - 1; list:Refresh() end)
    list.prev:SetPoint("TOPRIGHT", parent, "TOPRIGHT", -70, pagerY)
    list.next = Button(parent, ">", 28, 20, function() list.page = list.page + 1; list:Refresh() end)
    list.next:SetPoint("LEFT", list.prev, "RIGHT", 34, 0)
    list.pageText = Label(parent, "GameFontHighlightSmall")
    list.pageText:SetPoint("CENTER", list.prev, "RIGHT", 17, 0)
    list.count = Label(parent, "GameFontDisableSmall")
    list.count:SetPoint("TOPLEFT", 8, pagerY - 4)

    function list:SetData(data, emptyText)
        self.data, self.page, self.emptyText = data, 1, emptyText
        self:Refresh()
    end

    function list:Refresh()
        local col = columns[self.sortCol]
        if col and col.sort then
            local key, dir = col.sort, self.sortDir
            table.sort(self.data, function(a, b)
                local va, vb = key(a), key(b)
                if va == vb then return false end
                if va == nil then return false end
                if vb == nil then return true end
                if dir > 0 then return va < vb else return va > vb end
            end)
        end
        local pages = math.max(1, math.ceil(#self.data / ROWS))
        self.page = math.min(math.max(1, self.page), pages)
        for r = 1, ROWS do
            local item = self.data[(self.page - 1) * ROWS + r]
            local row = self.rows[r]
            row.item = item
            if item then
                for i, c in ipairs(columns) do row.cells[i]:SetText(c.text(item) or "") end
                row:Show()
            else
                row:Hide()
            end
        end
        self.empty:SetText(#self.data == 0 and (self.emptyText or "") or "")
        self.pageText:SetText(self.page .. "/" .. pages)
        self.count:SetText(#self.data .. (opts.noun or " rows"))
        if self.page > 1 then self.prev:Enable() else self.prev:Disable() end
        if self.page < pages then self.next:Enable() else self.next:Disable() end
    end

    return list
end

local function FactionButton(parent, onChange)
    local b = Button(parent, "", 110, 22, nil)
    b.Sync = function(self) self:SetText(ViewFaction() .. " AH") end
    b:SetScript("OnClick", function(self)
        local f, nextF = ViewFaction(), "Alliance"
        for i, name in ipairs(FACTIONS) do if name == f then nextF = FACTIONS[i % #FACTIONS + 1] end end
        view.faction = nextF
        self:Sync(); onChange()
    end)
    return b
end

-- -------------------------------------------------------------------------
-- Scan tab
-- -------------------------------------------------------------------------
local function BuildScan(p)
    p.where = Label(p, "GameFontNormal");          p.where:SetPoint("TOPLEFT", 8, -4)
    p.status = Label(p, "GameFontHighlightLarge"); p.status:SetPoint("TOPLEFT", 8, -28); p.status:SetWidth(W - 60)
    p.detail = Label(p, "GameFontHighlightSmall"); p.detail:SetPoint("TOPLEFT", 8, -52); p.detail:SetWidth(W - 60)

    local bar = CreateFrame("StatusBar", nil, p)
    bar:SetSize(W - 52, 20); bar:SetPoint("TOPLEFT", 8, -72)
    bar:SetStatusBarTexture("Interface\\TargetingFrame\\UI-StatusBar")
    bar:SetStatusBarColor(0.2, 0.6, 1.0)
    bar:SetMinMaxValues(0, 100)
    local bg = bar:CreateTexture(nil, "BACKGROUND"); bg:SetAllPoints(); bg:SetColorTexture(0, 0, 0, 0.5)
    bar.text = Label(bar, "GameFontHighlightSmall"); bar.text:SetPoint("CENTER")
    p.bar = bar

    p.scanBtn = Button(p, "Scan", 140, 26, function() A:StartScan() end)
    p.scanBtn:SetPoint("TOPLEFT", 8, -102)
    p.catBtn = Button(p, "Scan by category", 140, 26, function() A:StartFullScan() end)
    p.catBtn:SetPoint("LEFT", p.scanBtn, "RIGHT", 8, 0)
    p.cancelBtn = Button(p, "Cancel", 90, 26, function() A:CancelScan() end)
    p.cancelBtn:SetPoint("LEFT", p.catBtn, "RIGHT", 8, 0)
    p.fast = Label(p, "GameFontHighlightSmall"); p.fast:SetPoint("TOPLEFT", 10, -136); p.fast:SetWidth(W - 60)

    local head = Label(p, "GameFontNormal", "This realm's data"); head:SetPoint("TOPLEFT", 8, -166)
    local cols = { { "Faction", 90 }, { "Your last scan", 150 }, { "Price data (everyone)", 170 }, { "Seen while browsing", 140 } }
    p.grid = {}
    local x = 10
    for c, col in ipairs(cols) do
        local h = Label(p, "GameFontNormalSmall", col[1]); h:SetPoint("TOPLEFT", x, -188)
        p.grid[c] = {}
        for r = 1, 3 do
            local fs = Label(p, "GameFontHighlightSmall"); fs:SetPoint("TOPLEFT", x, -188 - r * 18)
            p.grid[c][r] = fs
        end
        x = x + col[2]
    end

    p.hint = Label(p, "GameFontDisableSmall",
        "Scans and recorded recipes are saved when you log out or /reload; the AHOracle watcher uploads them.\n"
        .. "The fast scan reads the whole AH in one query (allowed about every 15 minutes).")
    p.hint:SetPoint("BOTTOMLEFT", 8, 6); p.hint:SetWidth(W - 60)
end

local function UpdateScan(p)
    local faction = A:DetectFaction()
    local atAH = AtAuctionHouse()
    p.where:SetText(string.format("%s-%s  |cff888888|r  %s", A:RegionCode(), A:RealmName(),
        atAH and faction and ("|cffffffff" .. faction .. " auction house|r") or "|cff888888not at an auction house|r"))

    local scanning = A.state == A.STATE.SCANNING
    if scanning then
        p.status:SetText(string.format("Scanning... %d%%", A.progress or 0))
        p.detail:SetText(tostring(A.scanDetail or ""))
    elseif A.state == A.STATE.COMPLETE and A.lastStats then
        p.status:SetText("|cff55ff55Scan complete|r")
        p.detail:SetText(string.format("%d listings from the %s AH in %ds.",
            A.lastStats.listings, A.lastStats.faction, A.lastStats.seconds))
    elseif not atAH then
        p.status:SetText("Open an auction house to scan")
        p.detail:SetText("")
    else
        local hrs = A:HoursSince(A:LastScanTime(faction))
        if not hrs then
            p.status:SetText("|cffffcc55Nobody has scanned this AH yet|r")
            p.detail:SetText("A scan starts this realm's price history.")
        elseif hrs >= (A.db.settings.staleHours or 24) then
            p.status:SetText(string.format("|cffffcc55Data is %s old|r", A.FormatAge(A:LastScanTime(faction)):gsub(" ago", "")))
            p.detail:SetText("A fresh scan updates prices for everyone.")
        else
            p.status:SetText("Ready")
            p.detail:SetText("Last full scan " .. A.FormatAge(A:LastScanTime(faction)) .. ".")
        end
    end
    p.bar:SetValue(A.progress or 0)
    p.bar.text:SetText(string.format("%d%%", A.progress or 0))

    local fast = false
    if atAH then
        local ok, res = pcall(A.CanFastScan, A)
        fast = ok and res
    end
    if scanning then p.scanBtn:Disable(); p.catBtn:Disable(); p.cancelBtn:Enable()
    elseif atAH and faction then p.scanBtn:Enable(); p.catBtn:Enable(); p.cancelBtn:Disable()
    else p.scanBtn:Disable(); p.catBtn:Disable(); p.cancelBtn:Disable() end
    p.fast:SetText(not atAH and "" or fast and "|cff55ff55Fast scan ready.|r Scan reads the whole AH at once."
        or "|cffffcc55Fast scan is on cooldown.|r Scan will go category by category (slower) until it's ready.")

    for r, f in ipairs(FACTIONS) do
        local own = A:GetScan(f)
        local server = A:FactionData(f)
        local frag = A:GetFragments(f)
        p.grid[1][r]:SetText(f)
        p.grid[2][r]:SetText(own and string.format("%s, %d listings", A.FormatAge(own.scan_timestamp), #own.listings) or "|cff666666never|r")
        p.grid[3][r]:SetText(server and server.last_scan and server.last_scan > 0 and A.FormatAge(server.last_scan) or "|cff666666none|r")
        p.grid[4][r]:SetText(#frag.listings > 0 and string.format("%d prices", #frag.listings) or "|cff666666-|r")
    end
end

-- -------------------------------------------------------------------------
-- Prices tab
-- -------------------------------------------------------------------------
-- All priced items for a faction: server data, else this account's last scan.
local function PriceRows(faction)
    local rows, source = {}, nil
    local f = A:FactionData(faction)
    if f and f.items and next(f.items) then
        source = "Price data from " .. A.FormatAge(f.last_data or f.last_scan) .. " (everyone's scans)"
        for id, r in pairs(f.items) do
            rows[#rows + 1] = { id = id, market = r[1] or 0, min = r[2] or 0, avg7 = r[3] or 0, sold = r[4] or 0 }
        end
    else
        local scan = A:GetScan(faction)
        if scan then
            source = "From your scan " .. A.FormatAge(scan.scan_timestamp) .. " (no shared price data yet)"
            local mins = {}
            for _, l in ipairs(scan.listings) do
                local m = mins[l.item_id]
                if not m or l.unit_buyout_price < m then mins[l.item_id] = l.unit_buyout_price end
            end
            for id, m in pairs(mins) do rows[#rows + 1] = { id = id, market = m, min = m, avg7 = 0, sold = 0 } end
        end
    end
    return rows, source
end

local function BuildPrices(p)
    local box = CreateFrame("EditBox", nil, p, "InputBoxTemplate")
    box:SetSize(240, 20); box:SetPoint("TOPLEFT", 14, -4); box:SetAutoFocus(false)
    box.placeholder = Label(box, "GameFontDisableSmall", "Search, or shift-click an item")
    box.placeholder:SetPoint("LEFT", 4, 0)
    box:SetScript("OnTextChanged", function(self)
        self.placeholder:SetShown(self:GetText() == "")
        if p.pending then return end
        p.pending = true
        C_Timer.After(0.3, function() p.pending = false; p:Load() end)
    end)
    box:SetScript("OnEscapePressed", function(self) self:ClearFocus() end)
    box:SetScript("OnEnterPressed", function(self) self:ClearFocus() end)
    p.box = box
    -- Shift-clicking an item while the box has focus puts the item in it.
    if ChatEdit_InsertLink then
        hooksecurefunc("ChatEdit_InsertLink", function(link)
            if box:HasFocus() and link then box:SetText(link) end
        end)
    end

    p.faction = FactionButton(p, function() p:Load() end)
    p.faction:SetPoint("LEFT", box, "RIGHT", 12, 0)
    p.source = Label(p, "GameFontDisableSmall"); p.source:SetPoint("LEFT", p.faction, "RIGHT", 10, 0)
    p.source:SetWidth(200)

    p.list = CreateList(p, {
        { label = "Item", width = 230, text = function(i) return ColoredName(i.id) end,
          sort = function(i) return (ItemInfo(i.id)) or "~" end },
        { label = "Market", width = 82, justify = "RIGHT", text = function(i) return Money(i.market) end, sort = function(i) return i.market end },
        { label = "Min buyout", width = 82, justify = "RIGHT", text = function(i) return Money(i.min) end, sort = function(i) return i.min end },
        { label = "7-day avg", width = 82, justify = "RIGHT", text = function(i) return Money(i.avg7) end, sort = function(i) return i.avg7 end },
        { label = "Sold 14d", width = 54, justify = "RIGHT", text = function(i) return i.sold > 0 and tostring(i.sold) or "|cff666666-|r" end, sort = function(i) return i.sold end },
    }, {
        top = -32, sortCol = 5, noun = " items",
        onEnter = function(row, i)
            GameTooltip:SetOwner(row, "ANCHOR_RIGHT")
            GameTooltip:SetHyperlink("item:" .. i.id)
            GameTooltip:Show()
        end,
        onClick = function(i)
            local _, link = ItemInfo(i.id)
            if IsModifiedClick and IsModifiedClick("CHATLINK") and link and ChatEdit_InsertLink then ChatEdit_InsertLink(link) end
        end,
    })

    function p:Load()
        local faction = ViewFaction()
        self.faction:Sync()
        local rows, source = PriceRows(faction)
        self.source:SetText(source or "")
        local q = strtrim(self.box:GetText() or "")
        local id = tonumber(q:match("item:(%d+)") or q:match("^(%d+)$") or "")
        local out
        if id then
            out = {}
            for _, r in ipairs(rows) do if r.id == id then out[1] = r end end
        elseif q ~= "" then
            q = string.lower(q)
            out = {}
            for _, r in ipairs(rows) do
                local name = ItemInfo(r.id)
                if name and string.find(string.lower(name), q, 1, true) then out[#out + 1] = r end
            end
        else
            out = rows
        end
        self.list:SetData(out, source and "No items match." or
            "No price data for this AH yet. Scan it, or let the watcher download realm prices.")
    end
end

-- -------------------------------------------------------------------------
-- Recipes tab
-- -------------------------------------------------------------------------
local function PriceRecipe(r, faction)
    local cost, missing = 0, {}
    for _, pair in ipairs(r.reagents) do
        local id, n = pair[1], pair[2]
        local unit = VendorPrice(id) or UnitPrice(id, faction)
        if unit then cost = cost + unit * n else missing[#missing + 1] = id end
    end
    local units = r.made_min or 1
    local sell = r.output_item_id and UnitPrice(r.output_item_id, faction)
    local profit = (sell and #missing == 0) and math.floor(sell * units * (1 - (AH_CUT[faction] or 0.05))) - cost or nil
    return { recipe = r, cost = cost, missing = missing, units = units, sell = sell, profit = profit }
end

local function BuildRecipes(p)
    p.prof = Button(p, "All professions", 150, 22, function()
        local names = {}
        for _, r in pairs(A:RecipeBucket().list) do names[r.profession] = true end
        local list = { "All" }
        for n in pairs(names) do list[#list + 1] = n end
        table.sort(list, function(a, b) return a == "All" or (b ~= "All" and a < b) end)
        local nextP = list[1]
        for i, n in ipairs(list) do if n == view.profession then nextP = list[i % #list + 1] end end
        view.profession = nextP
        p:Load()
    end)
    p.prof:SetPoint("TOPLEFT", 8, -4)
    p.faction = FactionButton(p, function() p:Load() end)
    p.faction:SetPoint("LEFT", p.prof, "RIGHT", 8, 0)
    p.note = Label(p, "GameFontDisableSmall"); p.note:SetPoint("LEFT", p.faction, "RIGHT", 10, 0)
    p.note:SetWidth(270)

    p.list = CreateList(p, {
        { label = "Recipe", width = 230, text = function(x)
            local out = x.recipe.output_item_id
            return (out and ColoredName(out) or ("|cffffd200" .. x.recipe.name .. "|r"))
                .. (x.units > 1 and (" |cff888888x" .. x.units .. "|r") or "")
          end, sort = function(x) return x.recipe.name end },
        { label = "Craft cost", width = 90, justify = "RIGHT", text = function(x)
            return (#x.missing > 0 and "|cffffcc55~|r" or "") .. Money(x.cost)
          end, sort = function(x) return x.cost end },
        { label = "Sells for", width = 90, justify = "RIGHT", text = function(x) return Money(x.sell and x.sell * x.units) end,
          sort = function(x) return x.sell end },
        { label = "Profit", width = 100, justify = "RIGHT", text = function(x)
            if not x.profit then return "|cff666666-|r" end
            local s = A.FormatMoney(math.abs(x.profit))
            return x.profit >= 0 and ("|cff55ff55+|r" .. s) or ("|cffff5555-|r" .. s)
          end, sort = function(x) return x.profit end },
    }, {
        top = -32, sortCol = 4, noun = " recipes",
        onEnter = function(row, x)
            GameTooltip:SetOwner(row, "ANCHOR_RIGHT")
            GameTooltip:AddLine(x.recipe.name, 1, 0.82, 0)
            GameTooltip:AddLine(x.recipe.profession, 0.7, 0.7, 0.7)
            local faction = ViewFaction()
            for _, pair in ipairs(x.recipe.reagents) do
                local id, n = pair[1], pair[2]
                local vendor, ah = VendorPrice(id), UnitPrice(id, faction)
                local unit = vendor or ah
                GameTooltip:AddDoubleLine(string.format("%dx %s", n, ColoredName(id)),
                    unit and (A.FormatMoney(unit * n) .. (vendor and " |cff888888vendor|r" or "")) or "|cffffcc55no price|r",
                    1, 1, 1, 1, 1, 1)
            end
            local cut = AH_CUT[faction] or 0.05
            if x.sell then
                GameTooltip:AddDoubleLine(string.format("Sells for (after %d%% AH cut)", cut * 100),
                    A.FormatMoney(math.floor(x.sell * x.units * (1 - cut))), 0.7, 0.7, 0.7, 1, 1, 1)
            end
            GameTooltip:Show()
        end,
    })

    function p:Load()
        local faction = ViewFaction()
        self.faction:Sync()
        self.prof:SetText(view.profession == "All" and "All professions" or view.profession)
        local rows, total = {}, 0
        for _, r in pairs(A:RecipeBucket().list) do
            total = total + 1
            if view.profession == "All" or r.profession == view.profession then
                rows[#rows + 1] = PriceRecipe(r, faction)
            end
        end
        self.note:SetText(total > 0 and "Prices: vendor, else market value. ~ = a reagent has no price." or "")
        self.list:SetData(rows, "No recipes recorded yet. Open a profession window (or Enchanting) and its recipes are saved.")
    end
end

-- -------------------------------------------------------------------------
-- Settings tab
-- -------------------------------------------------------------------------
StaticPopupDialogs["AHORACLE_CLEAR"] = {
    text = "Delete this account's saved AHOracle scans and browsing data?\n(Recorded recipes are kept.)",
    button1 = YES or "Yes", button2 = NO or "No",
    OnAccept = function()
        A.db.scans, A.db.fragments = {}, {}
        A.db.diagnostics.lastFullScanAt, A.db.diagnostics.lastFragmentAt = 0, 0
        A:Print("Scan data cleared.")
        A:UpdateUI()
    end,
    timeout = 0, whileDead = true, hideOnEscape = true, preferredIndex = 3,
}

local function BuildSettings(p)
    local s = function(k) return function() return A.db.settings[k] end end
    local set = function(k) return function(v) A.db.settings[k] = v end end
    p.checks = {
        Check(p, "Record prices while browsing the AH (between full scans)", s("passiveScan"), set("passiveScan")),
        Check(p, "Show AHOracle prices in item tooltips", s("showTooltip"), set("showTooltip")),
        Check(p, "Open this window when the auction house opens", s("autoOpen"), set("autoOpen")),
        Check(p, "Show minimap button", function() return not A.db.settings.hideMinimapButton end,
            function(v) A.db.settings.hideMinimapButton = not v; A:UpdateMinimapButton() end),
    }
    for i, c in ipairs(p.checks) do c:SetPoint("TOPLEFT", 4, -4 - (i - 1) * 26) end

    local head = Label(p, "GameFontNormal", "About this data"); head:SetPoint("TOPLEFT", 8, -122)
    p.info = Label(p, "GameFontHighlightSmall"); p.info:SetPoint("TOPLEFT", 10, -142); p.info:SetWidth(W - 60)
    p.info:SetSpacing(3)

    p.clear = Button(p, "Clear scan data...", 150, 22, function() StaticPopup_Show("AHORACLE_CLEAR") end)
    p.clear:SetPoint("BOTTOMLEFT", 8, 8)
end

local function UpdateSettings(p)
    for _, c in ipairs(p.checks) do c:Sync() end
    local interface, season, hardcore = A:ClientInfo()
    local data = _G.AHOracleData
    local realm = A:RealmData()
    local connected = A:ConnectedRealms()
    local lines = {
        string.format("AHOracle %s  |cff888888|r  client interface %d%s%s", A.version, interface,
            season and season > 0 and (", season " .. season) or "", hardcore and ", hardcore" or ""),
        string.format("Realm: %s-%s%s", A:RegionCode(), A:RealmName(),
            #connected > 1 and ("  (connected: " .. table.concat(connected, ", ") .. ")") or ""),
        realm and string.format("Price data file: generated %s", A.FormatAge(data.generated_at))
            or "Price data file: |cffffcc55none for this realm|r (run the AHOracle watcher)",
        string.format("Recipes recorded for this game version: %d", (function()
            local n = 0; for _ in pairs(A:RecipeBucket().list) do n = n + 1 end; return n end)()),
        "Slash commands: /aho, /aho scan [categories], /aho price <item>, /aho tooltip",
    }
    p.info:SetText(table.concat(lines, "\n"))
end

-- -------------------------------------------------------------------------
-- Window
-- -------------------------------------------------------------------------
local TABS = {
    { key = "scan", label = "Scan", build = BuildScan, update = UpdateScan },
    { key = "prices", label = "Prices", build = BuildPrices },
    { key = "recipes", label = "Recipes", build = BuildRecipes },
    { key = "settings", label = "Settings", build = BuildSettings, update = UpdateSettings },
}

local function SelectTab(key)
    current = key
    for _, t in ipairs(TABS) do
        local on = t.key == key
        panels[t.key]:SetShown(on)
        local b = tabButtons[t.key]
        if on then b:LockHighlight(); b:GetFontString():SetTextColor(1, 1, 1)
        else b:UnlockHighlight(); b:GetFontString():SetTextColor(1, 0.82, 0) end
        if on and panels[t.key].Load then panels[t.key]:Load() end
    end
    A:UpdateUI()
end

function A:CreateUI()
    if frame then return frame end
    local ok, f = pcall(CreateFrame, "Frame", "AHOracleFrame", UIParent, "BasicFrameTemplateWithInset")
    if not ok then
        f = CreateFrame("Frame", "AHOracleFrame", UIParent, "BackdropTemplate")
        f:SetBackdrop({ bgFile = "Interface\\DialogFrame\\UI-DialogBox-Background-Dark",
            edgeFile = "Interface\\DialogFrame\\UI-DialogBox-Border", tile = true, tileSize = 32, edgeSize = 32,
            insets = { left = 8, right = 8, top = 8, bottom = 8 } })
        local close = CreateFrame("Button", nil, f, "UIPanelCloseButton")
        close:SetPoint("TOPRIGHT", -4, -4)
    end
    f:SetSize(W, H)
    f:SetPoint("CENTER")
    f:SetFrameStrata("HIGH")
    f:SetMovable(true); f:EnableMouse(true); f:SetClampedToScreen(true)
    f:RegisterForDrag("LeftButton")
    f:SetScript("OnDragStart", f.StartMoving)
    f:SetScript("OnDragStop", f.StopMovingOrSizing)
    f:Hide()
    tinsert(UISpecialFrames, "AHOracleFrame")   -- Escape closes it

    local title = f.TitleText or f:CreateFontString(nil, "OVERLAY", "GameFontNormal")
    if not f.TitleText then title:SetPoint("TOP", 0, -14) end
    title:SetText("AHOracle")

    local x = 12
    for _, t in ipairs(TABS) do
        local b = Button(f, t.label, 96, 22, function() SelectTab(t.key) end)
        b:SetPoint("TOPLEFT", x, -30)
        tabButtons[t.key] = b
        x = x + 100

        local p = CreateFrame("Frame", nil, f)
        p:SetPoint("TOPLEFT", 14, -60)
        p:SetPoint("BOTTOMRIGHT", -14, 10)
        t.build(p)
        p:Hide()
        panels[t.key] = p
    end

    -- Item names arrive asynchronously; redraw the visible list when they do.
    local names = CreateFrame("Frame", nil, f)
    names:RegisterEvent("GET_ITEM_INFO_RECEIVED")
    names:SetScript("OnEvent", function()
        if names.pending or not f:IsShown() then return end
        names.pending = true
        C_Timer.After(0.5, function()
            names.pending = false
            local p = panels[current]
            if p and p.list then p.list:Refresh() end
        end)
    end)

    -- Live parts (fast-scan cooldown, data age) refresh once a second while open.
    local elapsed = 0
    f:SetScript("OnUpdate", function(_, dt)
        elapsed = elapsed + dt
        if elapsed >= 1 then elapsed = 0; A:UpdateUI() end
    end)

    frame = f
    SelectTab("scan")
    return f
end

function A:ShowFrame(tabKey)
    local f = self:CreateUI()
    f:Show()
    SelectTab(tabKey or current)
end

function A:ToggleFrame()
    local f = self:CreateUI()
    if f:IsShown() then f:Hide() else self:ShowFrame() end
end

-- Called often (every scan page); only the live parts are redrawn here.
function A:UpdateUI()
    if not frame or not frame:IsShown() or not self.db then return end
    for _, t in ipairs(TABS) do
        if t.key == current and t.update then t.update(panels[t.key]) end
    end
end
