-- Prices.lua : price lookups, tooltips and scan suggestions
--
-- Reads AHOracleData, which the AHOracle watcher writes into
-- AHOracle_Data.lua (loaded at login / reload). Layout per realm:
--   AHOracleData.realms["US-Doomhowl"].factions.Horde = {
--     last_scan = <epoch of last full scan>, last_data = <epoch of newest data>,
--     items = { [itemID] = { market, min_buyout, avg7, sold14, day }, ... } }
-- All prices are copper per unit; 0 means unknown.

local A = _G.AHOracle

local FIELDS = { market = 1, min = 2, avg7 = 3, sold14 = 4, day = 5 }

-- -------------------------------------------------------------------------
-- Data access
-- -------------------------------------------------------------------------
function A:RealmData()
    local data = _G.AHOracleData
    if type(data) ~= "table" or type(data.realms) ~= "table" then return nil end
    local realm = self:RealmName()
    local exact = data.realms[self:RegionCode() .. "-" .. realm]
    if exact then return exact end
    -- Region unknown on this client: fall back to a unique realm-name match.
    local found
    for _, r in pairs(data.realms) do
        if r.realm == realm then
            if found then return nil end
            found = r
        end
    end
    return found
end

-- The faction whose prices matter right now: the AH you're standing at,
-- otherwise your own faction's AH.
function A:PriceFaction()
    return self:DetectFaction() or UnitFactionGroup("player")
end

function A:FactionData(faction)
    local realm = self:RealmData()
    return realm and realm.factions and realm.factions[faction or self:PriceFaction()]
end

function A:GetItemPrices(itemID, faction)
    local f = self:FactionData(faction)
    local row = f and f.items and f.items[tonumber(itemID)]
    if not row then return nil end
    return {
        market = row[1] or 0, min = row[2] or 0, avg7 = row[3] or 0,
        sold14 = row[4] or 0, day = row[5] or 0,
    }
end

-- Public API for other addons (price sources, like TSM's DBMarket):
--   AHOracle.API.GetPrice(itemID, "market" | "min" | "avg7" | "sold14" [, faction])
--   AHOracle.API.GetItemPrices(itemID [, faction]) -> table or nil
A.API = A.API or {}
function A.API.GetPrice(itemID, field, faction)
    local p = A:GetItemPrices(itemID, faction)
    if not p then return nil end
    local v = p[field or "market"]
    if v == nil and FIELDS[field] == nil then return nil end
    return (v and v > 0) and v or nil
end
function A.API.GetItemPrices(itemID, faction) return A:GetItemPrices(itemID, faction) end
function A.API.HasData() return A:RealmData() ~= nil end

-- -------------------------------------------------------------------------
-- Formatting
-- -------------------------------------------------------------------------
local function Money(copper)
    copper = math.floor(copper or 0)
    if GetCoinTextureString then return GetCoinTextureString(copper) end
    local g, s, c = math.floor(copper / 10000), math.floor(copper / 100) % 100, copper % 100
    if g > 0 then return string.format("%dg %02ds %02dc", g, s, c) end
    if s > 0 then return string.format("%ds %02dc", s, c) end
    return string.format("%dc", c)
end
A.FormatMoney = Money

local function Age(ts)
    if not ts or ts <= 0 then return "never" end
    local h = (time() - ts) / 3600
    if h < 1 then return "<1h ago" end
    if h < 48 then return string.format("%dh ago", math.floor(h)) end
    return string.format("%dd ago", math.floor(h / 24))
end
A.FormatAge = Age

-- -------------------------------------------------------------------------
-- Tooltips
-- -------------------------------------------------------------------------
local function ItemIDFromLink(link)
    return link and tonumber(link:match("item:(%d+)"))
end

local function AddPriceLines(tooltip, itemID)
    if not itemID or not A.db or not A.db.settings.showTooltip then return end
    if tooltip.__ahoracleDone == itemID then return end
    local faction = A:PriceFaction()
    local p = A:GetItemPrices(itemID, faction)
    if not p then return end
    tooltip.__ahoracleDone = itemID

    tooltip:AddLine(string.format("AHOracle (%s)", tostring(faction)), 0.4, 0.8, 1)
    if p.market > 0 then tooltip:AddDoubleLine("  Market", Money(p.market), 1, 1, 1, 1, 1, 1) end
    if p.min > 0 and p.min ~= p.market then
        tooltip:AddDoubleLine("  Min buyout", Money(p.min), 1, 1, 1, 1, 1, 1)
    end
    if p.avg7 > 0 then tooltip:AddDoubleLine("  7-day avg", Money(p.avg7), 1, 1, 1, 1, 1, 1) end
    if p.sold14 > 0 then
        tooltip:AddDoubleLine("  Sold (14d)", tostring(p.sold14), 1, 1, 1, 1, 1, 1)
    end
    tooltip:AddDoubleLine("  Price data", Age(p.day), 0.6, 0.6, 0.6, 0.6, 0.6, 0.6)
    tooltip:Show()
end

local function HookTooltip(tooltip)
    if not tooltip or tooltip.__ahoracleHooked then return end
    tooltip.__ahoracleHooked = true
    tooltip:HookScript("OnTooltipCleared", function(self) self.__ahoracleDone = nil end)
    if tooltip:HasScript("OnTooltipSetItem") then
        tooltip:HookScript("OnTooltipSetItem", function(self)
            local _, link = self:GetItem()
            AddPriceLines(self, ItemIDFromLink(link))
        end)
    end
end

local function InstallTooltips()
    if TooltipDataProcessor and TooltipDataProcessor.AddTooltipPostCall
       and Enum and Enum.TooltipDataType and Enum.TooltipDataType.Item then
        TooltipDataProcessor.AddTooltipPostCall(Enum.TooltipDataType.Item, function(tooltip, data)
            if tooltip == GameTooltip or tooltip == ItemRefTooltip then
                AddPriceLines(tooltip, data and data.id)
            end
        end)
        for _, tt in ipairs({ GameTooltip, ItemRefTooltip }) do
            if tt then tt:HookScript("OnTooltipCleared", function(self) self.__ahoracleDone = nil end) end
        end
    else
        HookTooltip(GameTooltip)
        HookTooltip(ItemRefTooltip)
    end
end

-- -------------------------------------------------------------------------
-- Scan suggestions
-- -------------------------------------------------------------------------

-- Most recent full scan of this realm+faction AH that we know of: ours, or
-- anyone's (from the server data).
function A:LastScanTime(faction)
    local own = self:GetScan(faction)
    local mine = own and own.scan_timestamp or 0
    local f = self:FactionData(faction)
    local theirs = f and f.last_scan or 0
    return math.max(mine, theirs)
end

local suggested = {}

function A:SuggestScan()
    if not self.db then return end
    local faction = self:DetectFaction()
    if not faction or suggested[faction] then return end
    local last = self:LastScanTime(faction)
    local stale = self.db.settings.staleHours or 24
    local hours = last > 0 and (time() - last) / 3600 or nil
    if hours and hours < stale then return end
    suggested[faction] = true
    if not hours then
        self:Print(string.format("Nobody has done a full scan of the %s AH on %s yet. "
            .. "Open |cffffff78/aho|r and click Scan to start this realm's price history.",
            faction, self:RealmName()))
    else
        self:Print(string.format("The %s AH on %s was last fully scanned %s. "
            .. "A scan from |cffffff78/aho|r refreshes prices for everyone.",
            faction, self:RealmName(), Age(last)))
    end
end

-- -------------------------------------------------------------------------
-- Events & slash commands
-- -------------------------------------------------------------------------
local events = CreateFrame("Frame")
events:RegisterEvent("PLAYER_LOGIN")
events:RegisterEvent("AUCTION_HOUSE_SHOW")
events:SetScript("OnEvent", function(_, event)
    if event == "PLAYER_LOGIN" then
        InstallTooltips()
        local realm = A:RealmData()
        if realm then
            local n = 0
            for _, f in pairs(realm.factions or {}) do
                for _ in pairs(f.items or {}) do n = n + 1 end
            end
            A:Print(string.format("Price data for %s: %d item prices, generated %s.",
                tostring(realm.realm), n, Age(realm.generated_at)))
        end
    elseif event == "AUCTION_HOUSE_SHOW" then
        A:SuggestScan()
    end
end)

local baseSlash = SlashCmdList["AHORACLE"]
SlashCmdList["AHORACLE"] = function(msg)
    local cmd, rest = strtrim(msg or ""):match("^(%S*)%s*(.-)$")
    cmd = string.lower(cmd or "")
    if cmd == "scan" then
        -- /aho scan: fast full-AH scan (category scan during its cooldown)
        -- /aho scan categories: always scan category by category
        if string.lower(rest or "") == "categories" then A:StartFullScan() else A:StartScan() end
    elseif cmd == "tooltip" then
        A.db.settings.showTooltip = not A.db.settings.showTooltip
        A:Print("Tooltip prices " .. (A.db.settings.showTooltip and "on." or "off."))
    elseif cmd == "price" then
        local id = ItemIDFromLink(rest) or tonumber(rest)
        local p = id and A:GetItemPrices(id)
        if not p then
            A:Print("No price data for that item on this realm.")
        else
            A:Print(string.format("%s: market %s, min %s, 7d avg %s, sold (14d) %d, data %s",
                rest, Money(p.market), Money(p.min), Money(p.avg7), p.sold14, Age(p.day)))
        end
    elseif cmd == "help" then
        A:Print("/aho - window | /aho scan [categories] - scan the AH | /aho tooltip - toggle tooltip prices | /aho price <item link or ID>")
    else
        baseSlash(msg)
    end
end
