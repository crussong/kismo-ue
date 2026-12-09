#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "KismoLibrary.generated.h"

class UBlueprint;
class UWidgetBlueprint;

/** Editor helpers for writing Blueprints and materials from scripts. Callable from editor Python as unreal.KismoLibrary.
 *  Graph functions take an Asset: a Blueprint (also widget and Animation Blueprints) or a Material. A material has one
 *  graph; any graph name selects it (ListGraphs calls it "Material"). */
UCLASS()
class UKismoLibrary : public UBlueprintFunctionLibrary
{
	GENERATED_BODY()

public:
	/** Names of all graphs of a Blueprint (event graphs, functions, macros, anim graphs, states, transitions),
	 *  or "Material" for a material. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static TArray<FString> ListGraphs(UObject* Asset);

	/** Like Ctrl+A, Del, Ctrl+V in the graph GraphName: removes every node, then imports the copy/paste text.
	 *  Nodes the editor never deletes (function entry, anim Output Pose, material result, state machine entry, state and
	 *  transition results) stay, and take over the position and links of their block in the text.
	 *  Returns the number of imported nodes, those kept nodes included. Compare it with the number of 'Begin Object' blocks
	 *  in the text: the editor silently drops nodes it refuses (e.g. calls to BlueprintInternalUseOnly functions).
	 *  OutRemoved = nodes removed first, OutImported = names of the imported nodes. Returns -1 if the graph does not exist. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static int32 ReplaceGraphNodes(UObject* Asset, FName GraphName, const FString& Text, int32& OutRemoved, TArray<FString>& OutImported);

	/** Like Ctrl+A, Ctrl+C in the graph GraphName: writes every node as copy/paste text (the format ReplaceGraphNodes
	 *  takes), the nodes the editor can't copy included. Returns the number of exported nodes, or -1 if there is no such graph. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static int32 ExportGraphNodes(UObject* Asset, FName GraphName, FString& OutText);

	/** Like selecting the root widget and Ctrl+C in the widget designer: writes the whole widget tree as copy/paste
	 *  text (the format ReplaceWidgetTree takes). Returns the number of exported widgets, 0 for an empty tree. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static int32 ExportWidgetTree(UWidgetBlueprint* Blueprint, FString& OutText);

	/** Like Ctrl+A, Del, Ctrl+V in the widget designer: removes the whole widget tree, then imports the copy/paste text as
	 *  the new tree (one root widget, or a canvas panel around several roots). Returns the number of imported widgets. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static int32 ReplaceWidgetTree(UWidgetBlueprint* Blueprint, const FString& Text);

	/** Overrides the parent function OverrideName (e.g. OnMouseButtonDown of UserWidget) with a graph that calls the custom
	 *  event EventName of the same Blueprint, passing every parameter with the same name, and returns the default value.
	 *  The custom event must exist and be compiled. Replaces an existing override graph. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static FString AddOverrideForwarder(UBlueprint* Blueprint, FName OverrideName, FName EventName);

	/** Adds a member variable (like the + in My Blueprint) with a basic pin category such as "int", "bool", "string",
	 *  "name", "text" or "real" (sub category "double" or "float"). Returns false if it exists or the category is empty. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static bool AddMemberVariable(UBlueprint* Blueprint, FName Name, FName PinCategory, FName PinSubCategory);

	/** Like AddMemberVariable, but as an array (e.g. "string" -> TArray<FString>). */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static bool AddArrayMemberVariable(UBlueprint* Blueprint, FName Name, FName PinCategory, FName PinSubCategory);

	/** Adds an object-reference member variable whose type is the class at ClassPath (e.g. "/Script/Engine.Actor").
	 *  Returns false if it exists or the class cannot be loaded. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static bool AddObjectMemberVariable(UBlueprint* Blueprint, FName Name, const FString& ClassPath);

	/** Adds a struct member variable (StructPath e.g. "/Script/CoreUObject.Vector"), as an array if bArray.
	 *  Returns false if it exists or the struct cannot be loaded. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static bool AddStructMemberVariable(UBlueprint* Blueprint, FName Name, const FString& StructPath, bool bArray);

	// ---- Building a Blueprint from nothing. Types are written as text: bool, int, int64, byte, float, double, string,
	// ---- name, text, vector, vector2d, rotator, transform, color, linearcolor, or object:<class>, class:<class>,
	// ---- softobject:<class>, softclass:<class>, interface:<class>, struct:<struct>, enum:<enum> with a path such as
	// ---- /Script/Engine.Actor, /Game/BP_Door (a Blueprint) or a short native name (Actor, StaticMeshComponent).
	// ---- A [] suffix makes an array; set<type> and map<key, value> make sets and maps (no nesting). Parameters are
	// ---- "Name:type". Every Add... is safe to run twice: what exists stays.

	/** Adds a member variable of any type (see above) with an optional default value as the editor writes it
	 *  (e.g. 3, true, (X=1,Y=2,Z=3)). Returns "ok: ..." or "Error: ...". */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static FString AddVariable(UBlueprint* Blueprint, FName Name, const FString& Type, const FString& DefaultValue);

	/** Sets a member variable's details-panel options from a JSON object, like the editor's checkboxes: "category",
	 *  "tooltip", "instance_editable", "read_only", "expose_on_spawn", "private" (true/false), "replication"
	 *  ("none", "replicated", "repnotify"; repnotify adds OnRep_<Name> like the editor), "rep_notify" (another
	 *  function name), "replication_condition" (e.g. "OwnerOnly", "SkipOwner", "InitialOnly"). Keys left out stay as
	 *  they are. Returns "ok: ..." or "Error: ...". */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static FString SetVariableOptions(UBlueprint* Blueprint, FName Name, const FString& OptionsJson);

	/** Implements an interface (like Class Settings > Implemented Interfaces > Add): a Blueprint Interface path
	 *  (/Game/BPI_Usable) or a native one (/Script/Module.Name). Its functions with outputs get their graphs; the others
	 *  are events for the EventGraph. Safe to run twice. Returns "ok: ..." or "Error: ...". */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static FString ImplementInterface(UBlueprint* Blueprint, const FString& Interface);

	/** Adds a function graph (like + Function) with input and output parameters ("Name:type"), pure if bPure.
	 *  For an existing function only the missing parameters are added. Returns "ok: ..." or "Error: ...". */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static FString AddFunction(UBlueprint* Blueprint, FName Name, const TArray<FString>& Inputs, const TArray<FString>& Outputs, bool bPure);

	/** Adds an event dispatcher (like + Event Dispatcher) with parameters ("Name:type"). For an existing one only the
	 *  missing parameters are added. Returns "ok: ..." or "Error: ...". */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static FString AddEventDispatcher(UBlueprint* Blueprint, FName Name, const TArray<FString>& Params);

	/** Adds a component (like + Add in the Components panel) of class ComponentClass (e.g. StaticMeshComponent or a path)
	 *  under Parent: a component of this Blueprint, of a parent Blueprint or of the native parent class (e.g. Mesh of a
	 *  Character). Parent None attaches scene components to the Blueprint's root like the editor does.
	 *  Returns "ok: ..." or "Error: ...". */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static FString AddComponent(UBlueprint* Blueprint, FName Name, const FString& ComponentClass, FName Parent);

	/** Sets a property of a component of this Blueprint (Component = its name) or of the class defaults (Component None),
	 *  like the Details panel. Property may be a path into structs (RelativeLocation.Z). Value is editor text: 3, true,
	 *  (X=1,Y=2,Z=3), an asset path. Returns "ok: ..." with the value as stored, or "Error: ...". */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static FString SetDefault(UBlueprint* Blueprint, FName Component, const FString& Property, const FString& Value);

	/** Creates (or extends) a user struct asset at AssetPath (e.g. /Game/Data/S_Item) with fields "Name:type".
	 *  Existing fields stay. The caller saves the asset. Returns "ok: ..." or "Error: ...". */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static FString CreateStruct(const FString& AssetPath, const TArray<FString>& Fields);

	/** Creates (or extends) a user enum asset at AssetPath (e.g. /Game/Data/E_State) with these entries (display names).
	 *  Existing entries stay. The caller saves the asset. Returns "ok: ..." or "Error: ...". */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static FString CreateEnum(const FString& AssetPath, const TArray<FString>& Entries);

	/** Like Ctrl+V into the graph GraphName without deleting anything. Returns the number of imported nodes (or -1 if the
	 *  graph does not exist), OutImported = their names. Pasted nodes get fresh GUIDs. Careful: a pasted node whose name
	 *  is taken renames the EXISTING node, so give pasted nodes unused names (the Python driver does). */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static int32 AddGraphNodes(UObject* Asset, FName GraphName, const FString& Text, TArray<FString>& OutImported);

	/** Names of the nodes of a graph (empty if it does not exist). */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static TArray<FString> ListGraphNodes(UObject* Asset, FName GraphName);

	/** Like dragging a wire from NodeA.PinA to NodeB.PinB, with the graph's connection rules (it may insert a conversion
	 *  node, or replace an existing link of a single-link pin). Returns "ok: ..." or "Error: ..." with the reason. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static FString LinkPins(UObject* Asset, FName GraphName, FName NodeA, FName PinA, FName NodeB, FName PinB);

	/** Breaks the link between NodeA.PinA and NodeB.PinB, or every link of NodeA.PinA when NodeB is None.
	 *  Returns "ok: N links broken" or "Error: ...". */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static FString UnlinkPins(UObject* Asset, FName GraphName, FName NodeA, FName PinA, FName NodeB, FName PinB);

	/** Deletes a node and its links, like selecting it and pressing Del. Returns "ok: ..." or "Error: ...". */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static FString RemoveGraphNode(UObject* Asset, FName GraphName, FName Node);

	/** Everything of a Blueprint that is not in its graphs, as JSON in the shape of a kismo_apply job: parent class
	 *  ("create"), "variables" (with defaults that differ from zero), "functions" (inputs, outputs, pure),
	 *  "dispatchers", "components" (class, parent, settings that differ from the class default; native components of the
	 *  parent with changed settings without a class) and class "defaults" that differ from the parent. Returns the JSON,
	 *  or "Error: ...". */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static FString ExportMembers(UBlueprint* Blueprint);

	/** Types a value into an input pin (number, bool, string, name, enum entry or its display name, struct text like
	 *  (X=1,Y=2,Z=3), an object or class path, or text for text pins). Validated by the graph like the editor does.
	 *  Returns "ok: ..." or "Error: ...". */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static FString SetPinDefault(UObject* Asset, FName GraphName, FName Node, FName Pin, const FString& Value);

	/** Sets a property of a node like its Details panel: for material nodes a property of the expression (R, Constant,
	 *  ParameterName, DefaultValue, Texture, ...), for other nodes a property of the node (a path like Node.PlayRate).
	 *  Returns "ok: ..." with the value as stored, or "Error: ...". */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static FString SetNodeProperty(UObject* Asset, FName GraphName, FName Node, const FString& Property, const FString& Value);

	/** Renders a widget Blueprint at Width x Height to a PNG, as it looks at runtime (Construct runs), over Background
	 *  (alpha 0 = transparent). Needs the full editor (not a commandlet). Returns "ok: <path>" or "Error: ...". */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static FString RenderWidget(UWidgetBlueprint* Blueprint, const FString& PngPath, int32 Width, int32 Height, FLinearColor Background);

	/** Renders a graph like the graph editor shows it, framed around all nodes, to a PNG (at most MaxSize pixels on the
	 *  longer side; above that it zooms out). Needs the full editor (not a commandlet). Returns "ok: <path> WxH" or "Error: ...". */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static FString RenderGraph(UObject* Asset, FName GraphName, const FString& PngPath, int32 MaxSize);

	/** Compiles a Blueprint or a material and returns every message as "Error: ...", "Warning: ..." or "Note: ...",
	 *  followed by a "Status: N errors, M warnings" line. */
	UFUNCTION(BlueprintCallable, Category = "Kismo")
	static TArray<FString> CompileWithLog(UObject* Asset);
};
