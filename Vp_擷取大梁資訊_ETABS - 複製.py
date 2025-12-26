from fileinput import filename
import sys
import comtypes.client
import pandas as pd
import numpy as np
import re

# --- 使用者設定 ---
USER_LOAD_COMBO = "SPECXF"

# --- 表格名稱 (TableKeys) ---
TABLE_ASSIGN = "Frame Assignments - Summary"
TABLE_COL_CONNECT = "Column Object Connectivity"
TABLE_BEAM_CONNECT = "Beam Object Connectivity"
TABLE_FORCES = "Element Forces - Beams"
TABLE_JOINTS = "Objects and Elements - Joints"

MATERIAL_FY_MAP = {"SN490": 3.3, "SM570": 4.28}
section_properties_cache = {}

def parse_beam_section(section_name):
    """
    (您提供的函式)
    解析 (BH/RH) 斷面名稱，並計算 Mp (tf-m)。
    """
    if section_name in section_properties_cache: return section_properties_cache[section_name]
    
    match = re.match(r'(BH|RH)(\d+\.?\d*)X(\d+\.?\d*)X(\d+\.?\d*)X(\d+\.?\d*)([A-Z0-9]+)', section_name, re.IGNORECASE)
    
    if not match:
        section_properties_cache[section_name] = {"Mp": 0}
        return section_properties_cache[section_name]
    
    try:
        H, B, t_web, t_flange = (float(g) / 10 for g in match.groups()[1:5])
        material = match.group(6).upper()
        
        Fy = MATERIAL_FY_MAP.get(material, 0)
        if Fy == 0: 
            for key in MATERIAL_FY_MAP:
                if material.startswith(key):
                    Fy = MATERIAL_FY_MAP[key]
                    break
            
            # ‼️ V13-Debug 修正 (移除 raise ValueError) ‼️
            if Fy == 0:
                if material not in getattr(parse_beam_section, "warned_materials", set()):
                    print(f"⚠️ 警告：在 MATERIAL_FY_MAP 中找不到鋼材 '{material}' (來自斷面 {section_name})。 Mp 將設為 0。")
                    if not hasattr(parse_beam_section, "warned_materials"):
                        parse_beam_section.warned_materials = set()
                    parse_beam_section.warned_materials.add(material)
                
                section_properties_cache[section_name] = {"Mp": 0}
                return section_properties_cache[section_name]
            # ‼️ V13-Debug 修正結束 ‼️

        Zp = ((B * t_flange) * (H / 2 - t_flange / 2) + (H - 2 * t_flange) / 2 * t_web * (H - 2 * t_flange) / 4) * 2
        Mp = Zp * Fy / 100 
        
        section_properties_cache[section_name] = {"Mp": Mp}
        return section_properties_cache[section_name]
    
    except (ValueError, IndexError) as e:
        print(f"警告：解析梁斷面 '{section_name}' 失敗: {e}")
        section_properties_cache[section_name] = {"Mp": 0}; return section_properties_cache[section_name]

def get_beam_direction(row):
    """輔助函式：根據座標判斷走向"""
    try:
        dx = abs(row['GlobalX_i'] - row['GlobalX_j'])
        dy = abs(row['GlobalY_i'] - row['GlobalY_j'])
        tolerance = 1e-5
        
        if dx > tolerance and dy < tolerance:
            return "X"
        elif dy > tolerance and dx < tolerance:
            return "Y"
        elif dx > dy:
            return "X (主要)"
        elif dy > dx:
            return "Y (主要)"
        else:
            return "其他"
    except Exception:
        return "N/A"

def connect_etabs():
    try:
        helper = comtypes.client.CreateObject("ETABSv1.Helper")
        helper = helper.QueryInterface(comtypes.gen.ETABSv1.cHelper)
        EtabsObject = helper.GetObject("CSI.ETABS.API.ETABSObject")
        SapModel = EtabsObject.SapModel
        print("✅ 成功連接到 ETABS。")
        
        if not SapModel.GetModelIsLocked():
            print("❌ 錯誤：模型未鎖定 (Unlocked)。")
            print("   請先執行分析並儲存，確保模型處於「鎖定」狀態。")
            sys.exit(-1)
        print("✅ 模型已鎖定，符合要求。")
        return SapModel
    except (OSError, comtypes.COMError):
        print("❌ 錯誤：無法連接到 ETABS。")
        sys.exit(-1)

def set_units(SapModel):
    """設定 ETABS API 單位為 ton-f, m"""
    ton_m_units = 12
    ret = SapModel.SetPresentUnits(ton_m_units)
    if ret == 0:
        print(f"✅ 單位已設定為: ton-f, m (代碼 12)")
    else:
        print(f"⚠️ 警告：設定單位失敗 (代碼: {ret})。")

def get_table_as_dataframe(SapModel, table_key, group_name=""):
    print(f"... 正在讀取資料表: {table_key}")
    try:
        field_key_list_input = [""]
        group_name_input = group_name if group_name else ""
        
        ret = SapModel.DatabaseTables.GetTableForDisplayArray(
            table_key, 
            field_key_list_input, 
            group_name_input
        )

        if ret[5] != 0:
            print(f"   [錯誤] API 呼叫成功，但回傳失敗代碼 (RetVal={ret[5]})。")
            return pd.DataFrame()

        field_keys = list(ret[2])
        num_records = ret[3]
        table_data = list(ret[4])
        
        if num_records == 0 or not table_data:
            print(f"   [資訊] 資料表 {table_key} 為空 (0 筆記錄)。")
            return pd.DataFrame(columns=field_keys)
        
        num_fields = len(field_keys)
        
        if num_records * num_fields != len(table_data):
            print(f"   [錯誤] 資料維度不匹配。")
            return pd.DataFrame()

        data_reshaped = np.array(table_data).reshape(num_records, num_fields)
        df = pd.DataFrame(data=data_reshaped, columns=field_keys)
        
        for col in df.columns:
            if pd.__version__ > '1.5.0':
                df[col] = pd.to_numeric(df[col], errors='coerce').fillna(df[col])
            else:
                df[col] = pd.to_numeric(df[col], errors='ignore')

        print(f"   ... 成功，共 {num_records} 筆記錄。")
        return df

    except Exception as e:
        print(f"   [錯誤] 讀取資料表 {table_key} 失敗。 API 錯誤: {e}")
        return pd.DataFrame()
# -----------------------------------------------------------

def get_girder_data():
    """
    (功能2) 使用 Database Tables 取得大梁資訊 (V16 - 最終修正版)
    """
    SapModel = connect_etabs()
    set_units(SapModel)
    
    print(f"\n--- 目標載重組合: {USER_LOAD_COMBO} ---")
    
    # 0. 檢查 Load Combo 是否存在
    try:
        ret_combos = SapModel.RespCombo.GetNameList()
        if ret_combos[2] != 0:
            print("⚠️ 警告：無法檢查載重組合列表 (API 錯誤)")
        else:
            all_combos = list(ret_combos[1])
            if USER_LOAD_COMBO not in all_combos:
                print(f"❌ 錯誤：找不到載重組合 '{USER_LOAD_COMBO}'。")
                return
            print(f"   (已確認載重組合 {USER_LOAD_COMBO} 存在)")
    except Exception as e:
        print(f"⚠️ 警告：檢查載重組合列表時出錯: {e}")

    # 1. 設定結果輸出的載重組合
    SapModel.Results.Setup.DeselectAllCasesAndCombosForOutput()
    SapModel.Results.Setup.SetComboSelectedForOutput(USER_LOAD_COMBO)

    # 2. 讀取所有需要的表格
    df_assign = get_table_as_dataframe(SapModel, TABLE_ASSIGN)
    df_col_conn = get_table_as_dataframe(SapModel, TABLE_COL_CONNECT)
    df_beam_conn = get_table_as_dataframe(SapModel, TABLE_BEAM_CONNECT)
    df_joints = get_table_as_dataframe(SapModel, TABLE_JOINTS)
    df_forces = get_table_as_dataframe(SapModel, TABLE_FORCES)
    
    # 檢查是否讀取成功
    if df_assign.empty or df_col_conn.empty or df_beam_conn.empty or df_forces.empty or df_joints.empty:
        print("❌ 錯誤：必要的資料表為空，無法繼續。")
        return

    # ‼️ V16 修正: 強制轉換所有 'merge keys' 為 str
    try:
        df_assign['UniqueName'] = df_assign['UniqueName'].astype(str)
        
        df_col_conn['UniqueName'] = df_col_conn['UniqueName'].astype(str)
        df_col_conn['UniquePtI'] = df_col_conn['UniquePtI'].astype(str)
        df_col_conn['UniquePtJ'] = df_col_conn['UniquePtJ'].astype(str)
        
        df_beam_conn['UniqueName'] = df_beam_conn['UniqueName'].astype(str)
        df_beam_conn['UniquePtI'] = df_beam_conn['UniquePtI'].astype(str)
        df_beam_conn['UniquePtJ'] = df_beam_conn['UniquePtJ'].astype(str)
        
        # ‼️ V16 修正: 使用 'ObjName' 而不是 'ElmName'
        df_joints['ObjName'] = df_joints['ObjName'].astype(str) 
        
        df_forces['UniqueName'] = df_forces['UniqueName'].astype(str)
    except KeyError as e:
        print(f"❌ 錯誤：在強制轉換類型時找不到欄位。API 可能已變更。錯誤: {e}")
        return
    except Exception as e:
        print(f"❌ 錯誤：強制轉換類型時發生未知錯誤: {e}")
        return
    print("\n... 成功將所有合併鍵 (merge keys) 強制轉換為字串 (str)。")

    # 3. 步驟 A: 建立「柱節點」索引
    df_cols = df_assign[df_assign["Type"] == "Column"]
    df_cols_w_joints = df_cols.merge(df_col_conn, on="UniqueName", how="left")
    
    column_joints_set = set(df_cols_w_joints["UniquePtI"]).union(set(df_cols_w_joints["UniquePtJ"]))
    
    if not column_joints_set:
        print("⚠️ 警告：模型中找不到任何柱節點。")
        return
    print(f"\n... 找到 {len(column_joints_set)} 個與柱相連的節點。")

    # 4. 步驟 B: 取得所有梁 (Beam) 並合併其端點
    df_beams_base = df_assign[df_assign["Type"] == "Beam"].copy()
    
    df_beams_w_joints = df_beams_base.merge(df_beam_conn[["UniqueName", "UniquePtI", "UniquePtJ"]], 
                                            on="UniqueName", how="left")
    
    # 5. 步驟 C: 篩選出「大梁 (Girders)」
    is_girder = df_beams_w_joints["UniquePtI"].isin(column_joints_set) | \
                df_beams_w_joints["UniquePtJ"].isin(column_joints_set)
    df_girders = df_beams_w_joints[is_girder].copy()
    
    if df_girders.empty:
        print("⚠️ 警告：找不到任何連接到柱的梁 (大梁)。")
        return
    print(f"... 找到 {len(df_girders)} 根大梁 (Girders)。")

    # 
    # ‼️‼️‼️ V16: 修正的「步驟 6 (處理走向)」 ‼️‼️‼️
    # 
    # ‼️ V16 修正: 使用 'ObjName'
    df_joints_xy = df_joints[["ObjName", "GlobalX", "GlobalY"]].copy()
    
    # (類型已在 V16 修正區塊中轉換)
        
    # 合併 i 點座標
    # ‼️ V16 修正: right_on="ObjName"
    df_girders = df_girders.merge(df_joints_xy, left_on="UniquePtI", right_on="ObjName")
    df_girders = df_girders.rename(columns={"GlobalX": "GlobalX_i", "GlobalY": "GlobalY_i"})
    
    # ‼️ V16 修正: drop(columns="ObjName")
    df_girders = df_girders.drop(columns="ObjName")
    
    # 合併 j 點座標
    # ‼️ V16 修正: right_on="ObjName"
    df_girders = df_girders.merge(df_joints_xy, left_on="UniquePtJ", right_on="ObjName", suffixes=('_i', '_j'))
    df_girders = df_girders.rename(columns={"GlobalX": "GlobalX_j", "GlobalY": "GlobalY_j"})
    
    # 計算走向
    df_girders["走向"] = df_girders.apply(get_beam_direction, axis=1)
    
    # ‼️‼️‼️ V16 步驟 6 結束 ‼️‼️‼️
    

    # 7. 步驟 E: 處理彎矩
    try:
        df_beam_forces = df_forces[
            df_forces["OutputCase"] == USER_LOAD_COMBO
        ].copy()
            
        key_col_forces = "UniqueName"

        df_forces_start = df_beam_forces.loc[df_beam_forces.groupby(key_col_forces)["Station"].idxmin()]
        df_forces_start = df_forces_start.rename(columns={"M3": "M3_start"})
        
        df_forces_end = df_beam_forces.loc[df_beam_forces.groupby(key_col_forces)["Station"].idxmax()]
        df_forces_end = df_forces_end.rename(columns={"M3": "M3_end"})
        
    except KeyError:
        print(f"❌ 錯誤：表格 {TABLE_FORCES} 的欄位名稱不是 'UniqueName', 'OutputCase', 'Station'。")
        return

    print("... 成功處理彎矩資料。")
    
    # 8. 步驟 F: 合併
    key_col_assign = "UniqueName"
    
    final_df = df_girders
    
    # (V16 修正: 類型已在上方轉換)
    final_df = final_df.merge(df_forces_start[[key_col_forces, "M3_start"]], 
                                left_on=key_col_assign, right_on=key_col_forces, how="left")
    final_df = final_df.merge(df_forces_end[[key_col_forces, "M3_end"]], 
                                left_on=key_col_assign, right_on=key_col_forces, how="left")

    print("... 正在解析斷面並計算 Mp ...")
    try:
        final_df['Mp'] = final_df['DesignSect'].apply(lambda x: parse_beam_section(x)['Mp'])
    except KeyError:
        print("❌ 錯誤：在 'Frame Assignments - Summary' 中找不到 'DesignSect' 欄位。")
        return
    except Exception as e:
        print(f"❌ 計算 Mp 時發生未知錯誤: {e}")
        final_df['Mp'] = -1.0

    # 9. 步驟 G: 整理並顯示
    final_df = final_df.rename(columns={
        "UniqueName": "梁編號 (Name)", 
        "Story": "樓層",
        "DesignSect": "梁斷面",
        "UniquePtI": "端點 i (Joint)",
        "UniquePtJ": "端點 j (Joint)",
        "M3_start": f"M3_start (ton-m) @ {USER_LOAD_COMBO}",
        "M3_end": f"M3_end (ton-m) @ {USER_LOAD_COMBO}",
        "Mp": "Mp (tf-m)"
    })
    
    desired_order = [
        "樓層", "梁編號 (Name)", "梁斷面", "Mp (tf-m)", "走向",
        "端點 i (Joint)", f"M3_start (ton-m) @ {USER_LOAD_COMBO}",
        "端點 j (Joint)", f"M3_end (ton-m) @ {USER_LOAD_COMBO}"
    ]
    final_order = [col for col in desired_order if col in final_df.columns]
    final_df = final_df[final_order]

    print("\n--- 大梁資訊擷取完畢 ---")
    print(final_df.to_string(index=False))

    try:
        output_filename = f"ETABS_Girder_Data_{USER_LOAD_COMBO}.csv"
        final_df.to_csv(output_filename, index=False, encoding='utf-8-sig')
        print(f"\n✅ 資料已儲存至 {output_filename}")
    except Exception as e:
        print(f"\n⚠️ 儲存 CSV 失敗: {e}")

# --- 執行主程式 ---
if __name__ == "__main__":
    if not 'pd' in globals():
        print("❌ 錯誤：此腳本需要 'pandas' 和 'numpy' 函式庫。")
        print("   請執行 'pip install pandas numpy' 來安裝。")
    else:
        get_girder_data()